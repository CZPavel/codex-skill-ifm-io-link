from __future__ import annotations

import io
import json
import threading
import urllib.error
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

import ifm_iot_core_client as ifm_client
import moneo_api_client as moneo_client
from common import EXIT_DEVICE, EXIT_SAFETY, EXIT_TRANSPORT, EXIT_VALIDATION, ToolError

ROOT = Path(__file__).resolve().parents[1]
PROFILE = (
    ROOT / ".github" / "skills" / "ifm-io-link" / "references" / "device-profiles.json"
)


class IoTHandler(BaseHTTPRequestHandler):
    writes = []
    requests = []
    identity = {"vendor": 310, "device": 1261, "product": "OPD101"}
    pdout = "00"
    isdu = {(684, 0): "00"}
    readback_mismatch = False
    accepted_request_code = "request"

    def log_message(self, *_args):
        return

    def _reply(self, payload, status=200):
        raw = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    @classmethod
    def addresses(cls):
        base = "/iolinkmaster/port[1]/iolinkdevice"
        return [
            "/getdatamulti",
            f"{base}/vendorid/getdata",
            f"{base}/deviceid/getdata",
            f"{base}/productname/getdata",
            f"{base}/pdin/getdata",
            f"{base}/pdout/getdata",
            f"{base}/pdout/setdata",
            f"{base}/iolreadacyclic",
            f"{base}/iolwriteacyclic",
        ]

    def do_GET(self):
        if self.path.endswith("/bad-json"):
            raw = b"not-json"
            self.send_response(200)
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
            return
        self._reply({"code": 200, "data": {"value": "direct"}})

    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0"))
        request = json.loads(self.rfile.read(length).decode("utf-8"))
        self.requests.append(request)
        address = request["adr"]
        if request.get("code") != self.accepted_request_code:
            self._reply({"code": 400, "cid": request["cid"], "data": {}})
            return
        if address == "/http-fail":
            self._reply({"error": "transport"}, status=503)
            return
        port_base = "/iolinkmaster/port[1]/iolinkdevice"
        if address == "gettree":
            self._reply(
                {
                    "code": 200,
                    "cid": request["cid"],
                    "data": {"addresses": self.addresses()},
                }
            )
        elif address == "/getdatamulti":
            paths = request["data"]["datatosend"]
            values = {
                f"{port_base}/vendorid/getdata": self.identity["vendor"],
                f"{port_base}/deviceid/getdata": self.identity["device"],
                f"{port_base}/productname/getdata": self.identity["product"],
            }
            self._reply(
                {
                    "code": 200,
                    "cid": request["cid"],
                    "data": {
                        path: {"code": 200, "data": {"value": values[path]}}
                        for path in paths
                    },
                }
            )
        elif address == "/querytree":
            self._reply({"code": 200, "cid": request["cid"], "data": {}})
        elif address.endswith("/pdin/getdata"):
            self._reply({"code": 200, "cid": request["cid"], "data": {"value": "0000"}})
        elif address.endswith("/pdout/getdata"):
            value = "FE" if self.readback_mismatch and self.writes else self.pdout
            self._reply({"code": 200, "cid": request["cid"], "data": {"value": value}})
        elif address.endswith("/iolreadacyclic"):
            key = (request["data"]["index"], request["data"]["subindex"])
            value = "FE" if self.readback_mismatch and self.writes else self.isdu.get(key, "00")
            self._reply({"code": 200, "cid": request["cid"], "data": {"value": value}})
        elif address.endswith("/pdout/setdata"):
            self.writes.append(request)
            type(self).pdout = request["data"]["newvalue"]
            self._reply({"code": 200, "cid": request["cid"], "data": {}})
        elif address.endswith("/iolwriteacyclic"):
            self.writes.append(request)
            key = (request["data"]["index"], request["data"]["subindex"])
            self.isdu[key] = request["data"]["value"]
            self._reply({"code": 200, "cid": request["cid"], "data": {}})
        elif address == "/fail":
            self._reply({"code": 503, "cid": request["cid"], "data": {}})
        else:
            self._reply({"code": 404, "cid": request["cid"], "data": {}})


@contextmanager
def iot_server(*, accepted_request_code="request"):
    IoTHandler.writes = []
    IoTHandler.requests = []
    IoTHandler.identity = {"vendor": 310, "device": 1261, "product": "OPD101"}
    IoTHandler.pdout = "00"
    IoTHandler.isdu = {(684, 0): "00"}
    IoTHandler.readback_mismatch = False
    IoTHandler.accepted_request_code = accepted_request_code
    server = ThreadingHTTPServer(("127.0.0.1", 0), IoTHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def mutation_args(url, backup, operation):
    return [
        "--base-url",
        url,
        "--port",
        "1",
        operation,
    ]


def approvals(backup):
    return [
        "--apply",
        "--expected-vendor-id",
        "310",
        "--expected-device-id",
        "1261",
        "--expected-product",
        "OPD101",
        "--confirm-product",
        "OPD101",
        "--backup-file",
        str(backup),
        "--confirm-maintenance-window",
        "--confirm-no-fieldbus-owner",
        "--profile",
        str(PROFILE),
        "--selector",
        "OPD101",
    ]


def test_iot_core_read_identity_discovery_and_pdin():
    with iot_server() as url:
        client = ifm_client.IoTCoreClient(url)
        discovery = ifm_client.discover_services(client, 1)
        assert discovery["services"]["isdu_write"]["discovered"] is True
        assert discovery["services"]["isdu_write"]["logical_service"] == "isdu_write"
        assert ifm_client.read_identity(client, 1, discovery) == {
            "vendor_id": 310,
            "device_id": 1261,
            "product_id": "OPD101",
        }
        assert client.call(ifm_client.device_path(1, "pdin/getdata"))["data"]["value"] == "0000"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [("310", 310), ("0136", 310), ("000498", 1176), ("0004ED", 1261), ("0x060B", 1547)],
)
def test_numeric_identity_accepts_decimal_and_iodd_hex(raw, expected):
    assert ifm_client.numeric_identity(raw) == expected


def test_auto_negotiates_numeric_code_with_read_only_gettree():
    with iot_server(accepted_request_code=10) as url:
        client = ifm_client.IoTCoreClient(url, code_format="auto")
        assert client.call(ifm_client.device_path(1, "pdin/getdata"))["code"] == 200
        assert [item["adr"] for item in IoTHandler.requests[:2]] == ["gettree", "gettree"]
        assert [item["code"] for item in IoTHandler.requests[:2]] == ["request", 10]


def test_iot_core_device_error_and_invalid_json():
    with iot_server() as url:
        client = ifm_client.IoTCoreClient(url)
        with pytest.raises(ToolError) as error:
            client.call("/fail")
        assert error.value.exit_code == EXIT_DEVICE
        with pytest.raises(ToolError) as error:
            client.direct_get("/bad-json")
        assert error.value.exit_code == EXIT_TRANSPORT
        with pytest.raises(ToolError) as error:
            client.call("/http-fail")
        assert error.value.exit_code == EXIT_TRANSPORT


def test_pdout_dry_run_statically_validates_profile_without_network(capsys):
    code = ifm_client.main(
        [
            "--base-url",
            "http://192.0.2.10",
            "--port",
            "1",
            "pdout-write",
            "18",
            "--profile",
            str(PROFILE),
            "--selector",
            "OPD101",
        ]
    )
    payload = json.loads(capsys.readouterr().out)
    assert code == 0
    assert payload["data"]["dry_run"] is True
    assert "Static validation passed" in payload["diagnostics"][0]

    code = ifm_client.main(
        [
            "--base-url",
            "http://192.0.2.10",
            "pdout-write",
            "GG",
            "--profile",
            str(PROFILE),
            "--selector",
            "OPD101",
        ]
    )
    assert code == EXIT_VALIDATION


def test_dv2131_pdout_requires_explicit_mode(capsys):
    code = ifm_client.main(
        [
            "--base-url",
            "http://192.0.2.10",
            "pdout-write",
            "0001",
            "--profile",
            str(PROFILE),
            "--selector",
            "DV2131",
        ]
    )
    payload = json.loads(capsys.readouterr().out)
    assert code == EXIT_VALIDATION
    assert payload["ok"] is False
    assert "ambiguous" in payload["diagnostics"][0]["message"]

    code = ifm_client.main(
        [
            "--base-url",
            "http://192.0.2.10",
            "pdout-write",
            "0001",
            "--profile",
            str(PROFILE),
            "--selector",
            "DV2131",
            "--mode-value",
            "V_OperatingMode=0",
        ]
    )
    assert code == 0


def test_guarded_isdu_write_creates_backup_and_verifies_readback(tmp_path, capsys):
    with iot_server() as url:
        backup = tmp_path / "backup.json"
        code = ifm_client.main(
            mutation_args(url, backup, "isdu-write")
            + ["684", "01"]
            + approvals(backup)
        )
        payload = json.loads(capsys.readouterr().out)
        saved = json.loads(backup.read_text(encoding="utf-8"))
        assert code == 0
        assert payload["ok"] is True
        assert payload["data"]["verified_hex"] == "01"
        assert saved["before"]["data"]["value"] == "00"
        assert saved["after"]["data"]["value"] == "01"
        assert saved["verified"] is True
        assert len(IoTHandler.writes) == 1


def test_guarded_pdout_write_discovers_and_verifies_readback(tmp_path, capsys):
    with iot_server() as url:
        backup = tmp_path / "pdout.json"
        code = ifm_client.main(
            mutation_args(url, backup, "pdout-write")
            + ["18"]
            + approvals(backup)
        )
        payload = json.loads(capsys.readouterr().out)
        assert code == 0
        assert payload["data"]["verified_hex"] == "18"
        assert payload["data"]["discovery"]["pdout_write"]["discovered"] is True
        assert json.loads(backup.read_text(encoding="utf-8"))["verified"] is True
        assert len(IoTHandler.writes) == 1


def test_readback_mismatch_is_device_error_with_rollback(tmp_path, capsys):
    with iot_server() as url:
        IoTHandler.readback_mismatch = True
        backup = tmp_path / "backup.json"
        code = ifm_client.main(
            mutation_args(url, backup, "isdu-write")
            + ["684", "01"]
            + approvals(backup)
        )
        payload = json.loads(capsys.readouterr().out)
        assert code == EXIT_DEVICE
        assert payload["ok"] is False
        assert "rollback" in payload["diagnostics"][1]
        assert json.loads(backup.read_text(encoding="utf-8"))["verified"] is False


@pytest.mark.parametrize(
    ("index", "value"),
    [(2209, "01"), (2, "82")],
)
def test_generic_isdu_write_refuses_read_only_and_system_command(index, value, capsys):
    code = ifm_client.main(
        [
            "--base-url",
            "http://192.0.2.10",
            "isdu-write",
            str(index),
            value,
            "--profile",
            str(PROFILE),
            "--selector",
            "OPD101",
        ]
    )
    assert code == EXIT_SAFETY
    assert json.loads(capsys.readouterr().out)["ok"] is False


def test_write_only_system_command_has_no_fake_preread(tmp_path, capsys):
    with iot_server() as url:
        backup = tmp_path / "command.json"
        code = ifm_client.main(
            mutation_args(url, backup, "system-command")
            + ["222", "--confirm-system-command", "222"]
            + approvals(backup)
        )
        payload = json.loads(capsys.readouterr().out)
        saved = json.loads(backup.read_text(encoding="utf-8"))
        assert code == 0
        assert payload["ok"] is True
        assert saved["readable_original_state"] is False
        assert saved["verified"] is False
        assert saved["after"]["verification_status"] == "acknowledged_without_readback"
        assert saved["before"]["command_original_state"] is None
        command_reads = [
            item
            for item in IoTHandler.requests
            if item["adr"].endswith("/iolreadacyclic")
            and item.get("data", {}).get("index") == 2
        ]
        assert command_reads == []
        assert IoTHandler.writes[0]["data"]["value"] == "DE"


def test_destructive_command_needs_additional_confirmation(capsys):
    code = ifm_client.main(
        [
            "--base-url",
            "http://192.0.2.10",
            "system-command",
            "130",
            "--confirm-system-command",
            "130",
            "--profile",
            str(PROFILE),
            "--selector",
            "OPD101",
        ]
    )
    assert code == EXIT_SAFETY
    assert "persistent-or-destructive" in capsys.readouterr().out


def test_wrong_identity_refuses_write_before_mutation(tmp_path, capsys):
    with iot_server() as url:
        IoTHandler.identity["device"] = 9999
        backup = tmp_path / "backup.json"
        code = ifm_client.main(
            mutation_args(url, backup, "pdout-write")
            + ["18"]
            + approvals(backup)
        )
        payload = json.loads(capsys.readouterr().out)
        assert code == EXIT_SAFETY
        assert payload["ok"] is False
        assert not IoTHandler.writes
        assert not backup.exists()


def test_live_selector_mismatch_refuses_conditional_pdout(tmp_path, capsys):
    with iot_server() as url:
        IoTHandler.identity = {"vendor": 310, "device": 1176, "product": "DV2131"}
        IoTHandler.isdu[(684, 0)] = "00"
        backup = tmp_path / "dv.json"
        code = ifm_client.main(
            [
                "--base-url",
                url,
                "--port",
                "1",
                "pdout-write",
                "0001",
                "--mode-value",
                "V_OperatingMode=1",
                "--apply",
                "--expected-vendor-id",
                "310",
                "--expected-device-id",
                "1176",
                "--expected-product",
                "DV2131",
                "--confirm-product",
                "DV2131",
                "--backup-file",
                str(backup),
                "--confirm-maintenance-window",
                "--confirm-no-fieldbus-owner",
                "--profile",
                str(PROFILE),
                "--selector",
                "DV2131",
            ]
        )
        payload = json.loads(capsys.readouterr().out)
        assert code == EXIT_SAFETY
        assert "selector" in payload["diagnostics"][0]["message"]
        assert not IoTHandler.writes
        assert not backup.exists()


class FakeResponse:
    def __init__(self, payload):
        self.payload = json.dumps(payload).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def read(self):
        return self.payload


def test_auth_is_environment_only_and_redacted(monkeypatch):
    seen = {}
    monkeypatch.setenv("IFM_IOT_USERNAME", "operator")
    monkeypatch.setenv("IFM_IOT_PASSWORD", "do-not-print")

    def fake_urlopen(request, **_kwargs):
        seen["body"] = json.loads(request.data)
        seen["headers"] = dict(request.header_items())
        return FakeResponse({"code": 200, "data": {}})

    monkeypatch.setattr(ifm_client.urllib.request, "urlopen", fake_urlopen)
    client = ifm_client.IoTCoreClient(
        "https://master.example", auth_mode="ifm-json", code_format="string"
    )
    assert client.call("gettree")["code"] == 200
    serialized = json.dumps(seen)
    assert "do-not-print" not in serialized
    assert seen["body"]["auth"]["passwd"] != "do-not-print"
    assert "auth.json" not in serialized

    with pytest.raises(ToolError, match="https"):
        ifm_client.IoTCoreClient(
            "http://master.example", auth_mode="ifm-json", code_format="string"
        )


def test_ca_file_must_exist():
    with pytest.raises(ToolError, match="CA file"):
        ifm_client.IoTCoreClient(
            "https://master.example", ca_file=Path("missing-ca.pem")
        )


def test_moneo_get_uses_bearer_and_query(monkeypatch):
    seen = {}

    def fake_urlopen(request, **_kwargs):
        seen["url"] = request.full_url
        seen["authorization"] = request.headers["Authorization"]
        return FakeResponse({"items": [{"id": "node"}]})

    monkeypatch.setattr(moneo_client.urllib.request, "urlopen", fake_urlopen)
    client = moneo_client.MoneoClient("https://example.moneo.ifm", "secret")
    data = client.get("/api/platform/v1/nodes", {"pageNumber": 2, "pageSize": 10})
    assert data["items"][0]["id"] == "node"
    assert seen["authorization"] == "Bearer secret"
    assert "pageNumber=2" in seen["url"]


def test_moneo_retries_429(monkeypatch):
    calls = {"count": 0}

    def fake_urlopen(_request, **_kwargs):
        calls["count"] += 1
        if calls["count"] == 1:
            raise urllib.error.HTTPError(
                "https://example.moneo.ifm/api",
                429,
                "Too Many Requests",
                {"Retry-After": "0"},
                io.BytesIO(b'{"title":"rate"}'),
            )
        return FakeResponse({"items": []})

    monkeypatch.setattr(moneo_client.urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(moneo_client.time, "sleep", lambda _delay: None)
    client = moneo_client.MoneoClient(
        "https://example.moneo.ifm", "secret", max_retries=1
    )
    assert client.get("/api/platform/v1/nodes", {}) == {"items": []}
    assert calls["count"] == 2
