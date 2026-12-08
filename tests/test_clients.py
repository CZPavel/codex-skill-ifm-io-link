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
            "/deviceinfo/serialnumber/getdata",
            "/deviceinfo/productcode/getdata",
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
        if self.path.endswith("/bad-json/getdata"):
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
        if address == "/http-fail/getdata":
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
        elif address == "/deviceinfo/serialnumber/getdata":
            self._reply({"code": 200, "data": {"value": "MASTER-TEST-1"}})
        elif address == "/deviceinfo/productcode/getdata":
            self._reply({"code": 200, "data": {"value": "AL1304"}})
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
                        path: {"code": 200, "data": {"value": values[path + "/getdata" if not path.endswith("/getdata") else path]}}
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
        elif address == "/fail/getdata":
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
        "--expected-master-serial",
        "MASTER-TEST-1",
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
            client.call("/fail/getdata")
        assert error.value.exit_code == EXIT_DEVICE
        with pytest.raises(ToolError) as error:
            client.direct_get("/bad-json/getdata")
        assert error.value.exit_code == EXIT_TRANSPORT
        with pytest.raises(ToolError) as error:
            client.call("/http-fail/getdata")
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
                "--expected-master-serial",
                "MASTER-TEST-1",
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

class TreeClient:
    def __init__(self, addresses):
        self.addresses = addresses

    def call(self, address, data=None):
        assert address == 'gettree'
        return {'code': 200, 'data': {'addresses': self.addresses}}


@pytest.mark.parametrize('port', [1, 2])
def test_discovery_scopes_identical_sensors_on_two_ports(port):
    addresses = IoTHandler.addresses()
    addresses += [p.replace('port[1]', 'port[2]') for p in addresses if 'port[1]' in p]
    result = ifm_client.discover_services(TreeClient(addresses), port)
    for key in ('vendor_id', 'device_id', 'product_name', 'pdin_read', 'pdout_read', 'pdout_write', 'isdu_read', 'isdu_write'):
        assert f'/port[{port}]/' in ifm_client.require_service(result, key)


def test_discovery_empty_port_never_falls_back():
    result = ifm_client.discover_services(TreeClient(IoTHandler.addresses()), 2)
    assert result['port_roots'] == []
    for key in ('vendor_id', 'pdin_read', 'pdout_write', 'isdu_read', 'isdu_write'):
        with pytest.raises(ToolError):
            ifm_client.require_service(result, key)


def test_discovery_rejects_multiple_master_or_device_subtrees():
    addresses = IoTHandler.addresses()
    addresses += [p.replace('/iolinkmaster/', '/othermaster/') for p in addresses if 'port[1]' in p]
    result = ifm_client.discover_services(TreeClient(addresses), 1)
    assert len(result['port_roots']) == 2
    with pytest.raises(ToolError):
        ifm_client.require_service(result, 'pdout_write')
    addresses = IoTHandler.addresses() + ['/iolinkmaster/port[1]/seconddevice/pdin/getdata']
    result = ifm_client.discover_services(TreeClient(addresses), 1)
    assert len(result['device_roots']) == 2
    with pytest.raises(ToolError):
        ifm_client.require_service(result, 'pdout_write')


def test_nonstandard_layout_requires_explicit_discovered_port_root():
    # Synthetic layout exercises a different model shape, not an AL1590 HW claim.
    addresses = [p.replace('/iolinkmaster/port[1]', '/solution/ports/X02') for p in IoTHandler.addresses()]
    client = TreeClient(addresses)
    assert not ifm_client.discover_services(client, 2)['services']['pdout_write']['discovered']
    result = ifm_client.discover_services(client, 2, '/solution/ports/X02')
    assert ifm_client.require_service(result, 'pdout_write').startswith('/solution/ports/X02/')
    result = ifm_client.discover_services(client, 2, '/solution/ports/X03')
    assert not result['services']['pdout_write']['discovered']
    with pytest.raises(ToolError, match='conflicts'):
        ifm_client.discover_services(client, 2, '/iolinkmaster/port[1]')


@pytest.mark.parametrize('address', ['/iolinkmaster/port[1]/iolinkdevice/pdout/setdata', '/x/iolwriteacyclic', '/master/setdata', '/subscriptions/subscribe', '/subscriptions/unsubscribe', '/nodered/deploy', '/unknownservice', '/x/setdata?value=1', '/x/%73etdata', '//external.example/setdata', '/x/../setdata'])
@pytest.mark.parametrize('method', ['call', 'direct_get'])
def test_raw_entry_points_refuse_mutation_and_unknown_without_network(address, method, monkeypatch):
    client = ifm_client.IoTCoreClient('http://127.0.0.1:1')
    monkeypatch.setattr(client, '_send', lambda *_: pytest.fail('must not send'))
    with pytest.raises(ToolError) as error:
        getattr(client, method)(address)
    assert error.value.exit_code == EXIT_SAFETY


def test_mutation_boolean_and_batch_cannot_bypass_gate(monkeypatch):
    client = ifm_client.IoTCoreClient('http://127.0.0.1:1')
    monkeypatch.setattr(client, '_send', lambda *_: pytest.fail('must not send'))
    with pytest.raises(ToolError):
        client.call('/x/pdout/setdata', {'newvalue': '01'}, mutation=True)
    with pytest.raises(ToolError):
        client.call('/getdatamulti', {'datatosend': ['/x/pdout/setdata']})


@pytest.mark.parametrize('command', ['call', 'get'])
def test_raw_cli_write_refused_before_any_request(command, capsys):
    with iot_server() as url:
        code = ifm_client.main(['--base-url', url, command, ifm_client.device_path(1, 'pdout/setdata')])
        assert code == EXIT_SAFETY
        assert IoTHandler.requests == []
        assert IoTHandler.writes == []
        assert not json.loads(capsys.readouterr().out)['ok']


def test_master_identity_has_scoped_evidence_and_no_sensor_fallback(capsys):
    with iot_server() as url:
        code = ifm_client.main(['--base-url', url, 'master-identity'])
        payload = json.loads(capsys.readouterr().out)
        assert code == 0
        assert payload['identity'] == {'serial_number': 'MASTER-TEST-1', 'product_id': 'AL1304'}
        assert payload['data']['evidence']['firmware']['status'] == 'unknown'
    result = ifm_client.read_master_identity(TreeClient(['/iolinkmaster/port[1]/iolinkdevice/serialnumber/getdata']))
    assert result['identity'] == {}


def test_wrong_master_serial_refuses_before_write(tmp_path, capsys):
    with iot_server() as url:
        backup = tmp_path / 'master.json'
        args = mutation_args(url, backup, 'pdout-write') + ['18'] + approvals(backup)
        args[args.index('MASTER-TEST-1')] = 'OTHER-MASTER'
        assert ifm_client.main(args) == EXIT_SAFETY
        assert not IoTHandler.writes
        assert not backup.exists()
        capsys.readouterr()


def test_identity_change_during_preread_refuses_write(tmp_path, capsys, monkeypatch):
    original = ifm_client.IoTCoreClient.call
    def changing_call(self, address, *args, **kwargs):
        result = original(self, address, *args, **kwargs)
        if address.endswith('/pdout/getdata'):
            IoTHandler.identity['device'] = 9999
        return result
    monkeypatch.setattr(ifm_client.IoTCoreClient, 'call', changing_call)
    with iot_server() as url:
        backup = tmp_path / 'changed.json'
        assert ifm_client.main(mutation_args(url, backup, 'pdout-write') + ['18'] + approvals(backup)) == EXIT_SAFETY
        assert not IoTHandler.writes
        assert backup.exists()
        assert not json.loads(backup.read_text())['verified']
        capsys.readouterr()


def test_mutation_timeout_is_sent_once_after_read_negotiation(tmp_path, capsys, monkeypatch):
    original = ifm_client.IoTCoreClient._call_once
    sent = []
    def timeout_write(self, address, data, code):
        if address.endswith('/pdout/setdata'):
            sent.append((address, code))
            raise ToolError('Ambiguous timeout after send', EXIT_TRANSPORT)
        return original(self, address, data, code)
    monkeypatch.setattr(ifm_client.IoTCoreClient, '_call_once', timeout_write)
    with iot_server(accepted_request_code=10) as url:
        backup = tmp_path / 'timeout.json'
        assert ifm_client.main(mutation_args(url, backup, 'pdout-write') + ['18'] + approvals(backup)) == EXIT_TRANSPORT
        assert len(sent) == 1
        assert sent[0][1] == 10
        assert [x['adr'] for x in IoTHandler.requests[:2]] == ['gettree', 'gettree']
        assert backup.exists()
        assert not json.loads(backup.read_text())['verified']
        capsys.readouterr()


def test_explicit_parent_path_cannot_capture_wrong_labelled_port():
    with pytest.raises(ToolError, match='different labelled port'):
        ifm_client.discover_services(TreeClient(IoTHandler.addresses()), 2, '/iolinkmaster')


def al1304_sanitized_tree():
    # Minimal own fixture based on observed AL1304 shape; no private capture data.
    def data(identifier):
        return {'identifier': identifier, 'type': 'data', 'subs': [{'identifier': 'getdata', 'type': 'service'}]}
    return {'identifier': '02-00-00-00-00-01', 'type': 'device', 'subs': [
        {'identifier': 'getdatamulti', 'type': 'service'},
        {'identifier': 'deviceinfo', 'type': 'structure', 'subs': [data(x) for x in ('productcode','serialnumber','swrevision','hwrevision')]},
        {'identifier': 'iolinkmaster', 'type': 'structure', 'subs': [
            {'identifier': 'port[4]', 'type': 'structure', 'subs': [
                {'identifier': 'iolinkdevice', 'type': 'structure', 'subs': [data(x) for x in ('vendorid','deviceid','productname','pdin')]}
            ]}
        ]}
    ]}


def test_observed_al1304_root_and_batch_resource_contract(monkeypatch):
    client = ifm_client.IoTCoreClient('http://127.0.0.1:1', code_format='string')
    values = {'/deviceinfo/productcode': 'AL1304', '/deviceinfo/serialnumber': 'TEST-MASTER',
              '/deviceinfo/swrevision': 'AL1x0x_cn_p2_v3.1.97', '/deviceinfo/hwrevision': 'AA',
              '/iolinkmaster/port[4]/iolinkdevice/vendorid': 310,
              '/iolinkmaster/port[4]/iolinkdevice/deviceid': 1313,
              '/iolinkmaster/port[4]/iolinkdevice/productname': 'EIO330'}
    requests = []
    def reply(address, data, code):
        requests.append((address,data))
        if address == 'gettree':
            return {'code': 200, 'data': al1304_sanitized_tree()}
        if address == '/getdatamulti':
            assert all(not path.endswith('/getdata') for path in data['datatosend'])
            return {'code': 200, 'data': {path: {'code': 200, 'data': values[path]} for path in data['datatosend']}}
        return {'code': 200, 'data': {'value': values[address.removesuffix('/getdata')]}}
    monkeypatch.setattr(client, '_call_once', reply)
    discovery = ifm_client.discover_services(client, 4)
    assert discovery['port_roots'] == ['/iolinkmaster/port[4]']
    assert ifm_client.read_identity(client,4,discovery) == {'vendor_id':310,'device_id':1313,'product_id':'EIO330'}
    master = ifm_client.read_master_identity(client,discovery)
    assert master['identity'] == {'serial_number':'TEST-MASTER','product_id':'AL1304', 'firmware':'AL1x0x_cn_p2_v3.1.97','hardware':'AA'}
    assert all('02-00-00-00-00-01' not in address for address,_ in requests)
    with pytest.raises(ToolError,match='no discovered getdata'):
        client.call('/getdatamulti',{'datatosend':['/unknown/resource']})


def test_batch_resource_validation_discovers_once_and_rejects_mutation_leaf(monkeypatch):
    client=ifm_client.IoTCoreClient('http://127.0.0.1:1',code_format='string')
    sent=[]
    def reply(address,data,code):
        sent.append(address)
        return {'code':200,'data': al1304_sanitized_tree() if address=='gettree' else {}}
    monkeypatch.setattr(client,'_call_once',reply)
    client.call('/getdatamulti',{'datatosend':['/deviceinfo/productcode']})
    assert sent == ['gettree','/getdatamulti']
    with pytest.raises(ToolError):
        client.call('/getdatamulti',{'datatosend':['/deviceinfo/productcode/setdata']})
    assert sent == ['gettree','/getdatamulti']


def test_getidentity_only_access_can_negotiate_without_tls_or_auth_bypass(monkeypatch):
    client=ifm_client.IoTCoreClient('http://127.0.0.1:1')
    sent=[]
    def reply(address,data,code):
        sent.append((address,code))
        if address=='/getidentity':
            return {'code':200,'data':{'security':{'securitymode':'enabled','passwordstatus':'must_change'}}}
        raise ToolError('Only getidentity service allowed.',EXIT_DEVICE)
    monkeypatch.setattr(client,'_call_once',reply)
    result=client.call('/getidentity')
    assert result['data']['security']['passwordstatus']=='must_change'
    assert sent == [('gettree','request'),('gettree',10),('/getidentity','request'),('/getidentity','request')]
