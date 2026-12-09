"""No hardware traffic: service safety and one-shot orchestration contracts."""
from contextlib import contextmanager
import hashlib
import json
from pathlib import Path

import pytest

from ifm_connector.o2d_service import O2DService, OPERATIONS


class Camera:
    def __init__(self):
        self.config = {"permissions": {"write": True, "model": "O2D542", "mac": "02:00:00:00:05:42",
                        "firmware": "1.33.30", "operations": list(OPERATIONS)}}
        self.host = "camera.invalid"
        self.timeout = .01
        self.rpc_port = 80
        self.params = {"DeviceType": "1:320", "IPAddressConfig": "0", "UpTime": "100", "EthernetFieldBus": "2"}
        self.network = {}
        self.calls = []
        self.fail = None

    def identity(self):
        return {"model": "O2D542", "mac": "02:00:00:00:05:42", "parameters": dict(self.params),
                "software": {"IFM_Software": "1.33.30"}}

    def _prebackup(self, args):
        self.calls.append("backup")
        return {"path": "native-backup"}

    @contextmanager
    def _session(self, edit=False):
        yield "session/"

    def _rpc(self, path, method, *args):
        self.calls.append(method)
        if method == self.fail:
            raise OSError("lost reply")
        if method == "getApplicationList":
            return []
        if method == "getAllParameterLimits":
            return {"EthernetFieldBus": {"values": ["0", "2"]}}
        if method == "setParameter":
            (self.network if path.endswith("network/") else self.params)[args[0]] = args[1]
        if method == "getParameter":
            return self.params[args[0]]
        if method == "getAllParameters":
            return self.network.copy()
        if method == "reboot":
            self.params["UpTime"] = "1"


@pytest.fixture
def setup(tmp_path):
    camera = Camera()
    service = O2DService(camera)
    service._camera = lambda host: camera
    args = {"apply": True, "backup_dir": str(tmp_path), "journal": str(tmp_path / "journal.jsonl"),
            "exclusive_operator_confirmed": True, "rollback_plan": "Restore native archive on isolated subnet",
            "physical_recovery_confirmed": True, "wait_seconds": .01}
    return camera, service, args


@pytest.mark.parametrize("operation", sorted(OPERATIONS))
def test_plan_is_offline(setup, operation):
    camera, service, _ = setup
    camera.identity = lambda: pytest.fail("Plan contacted camera")
    assert service.execute(operation)["network_access"] is False
    assert not camera.calls


@pytest.mark.parametrize("pin,value", [("write", False), ("firmware", "other"), ("mac", "---"), ("model", "O2D500")])
def test_wrong_scope_never_reaches_backup_or_mutation(setup, pin, value):
    camera, service, args = setup
    camera.config["permissions"][pin] = value
    with pytest.raises(PermissionError):
        service.execute("service-profinet-disable", args)
    assert "backup" not in camera.calls and "setParameter" not in camera.calls


def test_profinet_backups_before_write_and_verifies_reboot(setup):
    camera, service, args = setup
    result = service.execute("service-profinet-disable", args)
    assert result["outcome"] == "verified"
    assert camera.calls.index("backup") < camera.calls.index("setParameter")
    assert camera.calls.count("save") == camera.calls.count("reboot") == 1
    assert json.loads(Path(args["journal"]).read_text().splitlines()[-1])["phase"] == "verified"
    with pytest.raises(FileExistsError):
        service.execute("service-profinet-disable", args)
    assert camera.calls.count("save") == 1


def test_lost_staging_reply_stops_without_commit_or_replay(setup):
    camera, service, args = setup
    camera.fail = "setParameter"
    result = service.execute("service-profinet-disable", args)
    assert result["outcome"] == "uncertain"
    assert camera.calls.count("setParameter") == 1
    assert "save" not in camera.calls and "reboot" not in camera.calls


def test_network_requires_recovery_before_backup(setup):
    camera, service, args = setup
    args["physical_recovery_confirmed"] = False
    with pytest.raises(PermissionError):
        service.execute("service-network", args)
    assert not camera.calls


def test_network_persistence(setup):
    camera, service, args = setup
    args.update(address="192.0.2.10", mask="255.255.255.0", gateway="192.0.2.1", address_available_confirmed=True)
    result = service.execute("service-network", args)
    assert result["outcome"] == "verified"
    assert camera.calls.count("saveAndActivateConfig") == camera.calls.count("reboot") == 1


def test_reset_requires_explicit_observed_factory_state(setup):
    camera, service, args = setup
    args.update(verify_host="192.0.2.20", expected_factory_parameters={"EthernetFieldBus": "0"})
    result = service.execute("service-factory-reset", args)
    assert result["outcome"] == "uncertain"
    assert camera.calls.count("factoryReset") == 1 and "reboot" not in camera.calls


def test_package_hash_mismatch_never_contacts_camera(setup, tmp_path):
    camera, service, args = setup
    package = tmp_path / "test.swu"
    package.write_bytes(b"fixture")
    args.update(package=str(package), package_sha256="0" * 64, expected_firmware="1.33.30",
                package_compatibility_confirmed=True, interface="192.0.2.1")
    with pytest.raises(ValueError, match="hash"):
        service.execute("service-firmware", args)
    assert not camera.calls


def test_firmware_sends_entire_package_once_only_after_idle_and_success(setup, tmp_path, monkeypatch):
    camera, service, args = setup
    package = tmp_path / "test.swu"
    package.write_bytes(b"fixture")
    args.update(package=str(package), package_sha256=hashlib.sha256(b"fixture").hexdigest(),
                expected_firmware="1.33.30", package_compatibility_confirmed=True, interface="192.0.2.1")
    monkeypatch.setattr("ifm_connector.o2d_service.discover", lambda *a, **k: {"devices": [
        {"mac": camera.config["permissions"]["mac"], "host": camera.host, "model": "golden"}]})
    calls = []
    status = iter([{"Status": "0", "Error": "0", "Msg": "idle"},
                   {"Status": "3", "Error": "0", "Msg": "success"}])
    def http(method, path, **kwargs):
        calls.append(path)
        if path == "/getstatus.json":
            return json.dumps(next(status)).encode()
        if path == "/handle_post_request":
            assert kwargs["body"].read() == b"fixture"
            assert kwargs["headers"]["Content-Length"] == "7"
        return b""
    service._http = http
    assert service.execute("service-firmware", args)["outcome"] == "verified"
    assert calls.count("/handle_post_request") == calls.count("/reboot_to_live") == 1


def test_recovery_error_never_uploads_or_reboots_to_live(setup, tmp_path, monkeypatch):
    camera, service, args = setup
    package = tmp_path / "test.swu"
    package.write_bytes(b"fixture")
    args.update(package=str(package), package_sha256=hashlib.sha256(b"fixture").hexdigest(),
                expected_firmware="1.33.30", package_compatibility_confirmed=True, interface="192.0.2.1")
    monkeypatch.setattr("ifm_connector.o2d_service.discover", lambda *a, **k: {"devices": [
        {"mac": camera.config["permissions"]["mac"], "host": camera.host, "model": "golden"}]})
    paths = []
    def http(method, path, **kwargs):
        paths.append(path)
        return b'{"Status":"0","Error":"1","Msg":"failed"}'
    service._http = http
    assert service.execute("service-firmware", args)["outcome"] == "uncertain"
    assert paths[-1] == "/getstatus.json"
    assert "/handle_post_request" not in paths and "/reboot_to_live" not in paths


def test_temporary_address_single_mac_packet_from_retained_backup(setup, tmp_path, monkeypatch):
    import struct
    import zipfile
    camera, service, args = setup
    backup = tmp_path / "retained"
    backup.mkdir()
    archive = backup / "device.o2d5xxcfg"
    with zipfile.ZipFile(archive, "w") as output:
        output.writestr("device.json", "{}")
    (backup / "manifest.json").write_text(json.dumps({"identity": camera.identity(), "files": [
        {"name": archive.name, "sha256": hashlib.sha256(archive.read_bytes()).hexdigest()}]}))
    args.update(recovery_backup_dir=str(backup), interface="192.0.2.1", interface_mask="255.255.255.0",
                address="192.0.2.20", original_host="198.51.100.10", address_available_confirmed=True,
                arp_check_confirmed=True)
    camera.params["IPAddressConfig"] = "3"
    monkeypatch.setattr("ifm_connector.o2d_service.discover", lambda *a, **k: {"devices": [
        {"mac": camera.config["permissions"]["mac"], "host": "198.51.100.10", "model": "O2D542"}]})
    sent = []
    class Socket:
        def __enter__(self): return self
        def __exit__(self, *exc): pass
        def setsockopt(self, *args): pass
        def settimeout(self, value): pass
        def bind(self, addr): assert addr == ("192.0.2.1", 3321)
        def sendto(self, packet, peer): sent.append((packet, peer))
    monkeypatch.setattr("ifm_connector.o2d_service.socket.socket", lambda *a: Socket())
    assert service.execute("service-temporary-address", args)["outcome"] == "verified"
    assert len(sent) == 1 and sent[0][1] == ("192.0.2.255", 3321)
    assert len(sent[0][0]) == 20
    assert struct.unpack("!IHH4sH6s", sent[0][0])[-1] == bytes.fromhex("020000000542")
    assert "backup" not in camera.calls and "reboot" not in camera.calls
