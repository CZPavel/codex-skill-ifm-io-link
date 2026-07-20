from __future__ import annotations

import io
import json
import threading
import urllib.error
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

import ifm_iot_core_client as ifm_client
import moneo_api_client as moneo_client
from common import EXIT_SAFETY, EXIT_TRANSPORT, ToolError


class IoTHandler(BaseHTTPRequestHandler):
    writes = []
    identity = {"vendor": 310, "device": 1261, "product": "OPD101"}

    def log_message(self, *_args):
        return

    def _reply(self, payload, status=200):
        raw = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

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
        address = request["adr"]
        port_base = "/iolinkmaster/port[1]/iolinkdevice"
        if address == "/getdatamulti":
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
        elif address in {"gettree", "/querytree"}:
            self._reply({"code": 200, "cid": request["cid"], "data": {"identifier": "root"}})
        elif address.endswith("/pdin/getdata"):
            self._reply({"code": 200, "cid": request["cid"], "data": {"value": "0000"}})
        elif address.endswith("/pdout/getdata"):
            self._reply({"code": 200, "cid": request["cid"], "data": {"value": "00"}})
        elif address.endswith("/iolreadacyclic"):
            self._reply({"code": 200, "cid": request["cid"], "data": {"value": "01"}})
        elif address.endswith("/pdout/setdata") or address.endswith("/iolwriteacyclic"):
            self.writes.append(request)
            self._reply({"code": 200, "cid": request["cid"], "data": {}})
        elif address == "/fail":
            self._reply({"code": 503, "cid": request["cid"], "data": {}})
        else:
            self._reply({"code": 404, "cid": request["cid"], "data": {}})


@contextmanager
def iot_server():
    IoTHandler.writes = []
    IoTHandler.identity = {"vendor": 310, "device": 1261, "product": "OPD101"}
    server = ThreadingHTTPServer(("127.0.0.1", 0), IoTHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_iot_core_read_identity_tree_and_pdin():
    with iot_server() as url:
        client = ifm_client.IoTCoreClient(url)
        assert ifm_client.read_identity(client, 1) == {
            "vendor_id": 310,
            "device_id": 1261,
            "product_id": "OPD101",
        }
        assert client.call("gettree")["code"] == 200
        assert client.call(ifm_client.device_path(1, "pdin/getdata"))["data"]["value"] == "0000"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [("310", 310), ("0136", 310), ("000498", 1176), ("0004ED", 1261), ("0x060B", 1547)],
)
def test_numeric_identity_accepts_decimal_and_iodd_hex(raw, expected):
    assert ifm_client.numeric_identity(raw) == expected


def test_iot_core_device_error_and_invalid_json():
    with iot_server() as url:
        client = ifm_client.IoTCoreClient(url)
        with pytest.raises(ToolError) as error:
            client.call("/fail")
        assert error.value.exit_code == 4
        with pytest.raises(ToolError) as error:
            client.direct_get("/bad-json")
        assert error.value.exit_code == EXIT_TRANSPORT


def test_write_is_dry_run_by_default(capsys):
    code = ifm_client.main(
        [
            "--base-url",
            "http://192.0.2.10",
            "--port",
            "1",
            "pdout-write",
            "18",
        ]
    )
    payload = json.loads(capsys.readouterr().out)
    assert code == 0
    assert payload["data"]["dry_run"] is True
    assert "No network write was sent." in payload["diagnostics"]


def test_guarded_isdu_write_creates_backup(tmp_path, capsys):
    with iot_server() as url:
        backup = tmp_path / "backup.json"
        code = ifm_client.main(
            [
                "--base-url",
                url,
                "--port",
                "1",
                "isdu-write",
                "684",
                "01",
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
            ]
        )
        payload = json.loads(capsys.readouterr().out)
        assert code == 0
        assert payload["ok"] is True
        assert backup.is_file()
        assert json.loads(backup.read_text(encoding="utf-8"))["before"]["data"]["value"] == "01"
        assert len(IoTHandler.writes) == 1


def test_wrong_identity_refuses_write(tmp_path, capsys):
    with iot_server() as url:
        IoTHandler.identity["device"] = 9999
        code = ifm_client.main(
            [
                "--base-url",
                url,
                "--port",
                "1",
                "pdout-write",
                "18",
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
                str(tmp_path / "backup.json"),
            ]
        )
        payload = json.loads(capsys.readouterr().out)
        assert code == EXIT_SAFETY
        assert payload["ok"] is False
        assert not IoTHandler.writes


class FakeResponse:
    def __init__(self, payload):
        self.payload = json.dumps(payload).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def read(self):
        return self.payload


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
        "https://example.moneo.ifm",
        "secret",
        max_retries=1,
    )
    assert client.get("/api/platform/v1/nodes", {}) == {"items": []}
    assert calls["count"] == 2
