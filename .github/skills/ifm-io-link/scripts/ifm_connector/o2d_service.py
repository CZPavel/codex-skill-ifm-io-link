"""Guarded, one-shot services for empirically verified O2D542 AA 1.33.30.

No network access occurs during planning. Never retry a mutation after ambiguity.
The caller must serialize all operators and retain the journal and native backup.
"""
from __future__ import annotations

import hashlib
import http.client
import ipaddress
import json
from pathlib import Path
import re
import socket
import struct
import zipfile
import time
import xmlrpc.client

from .vision import MAIN_PATH, O2DAdapter, discover, utc_now

OPERATIONS = frozenset({"service-network", "service-profinet-disable", "service-firmware", "service-factory-reset", "service-temporary-address"})


def _mac(value):
    value = str(value).lower()
    if not re.fullmatch(r"(?:[0-9a-f]{12}|[0-9a-f]{2}(?::[0-9a-f]{2}){5}|[0-9a-f]{2}(?:-[0-9a-f]{2}){5})", value):
        raise PermissionError("An exact six-byte MAC is required")
    return value.replace(":", "").replace("-", "")


class O2DService:
    """Use execute(operation, args); apply defaults to false (fully offline plan)."""

    def __init__(self, adapter):
        self.adapter = adapter
        self.report = None
        self.journal = None

    def _identity(self, camera, firmware):
        identity = camera.identity()
        pins = self.adapter.config.get("permissions", {})
        if identity.get("model") != "O2D542" or pins.get("model") != "O2D542":
            raise PermissionError("Service requires exact O2D542 model")
        if _mac(identity.get("mac", "")) != _mac(pins.get("mac", "")):
            raise PermissionError("Camera MAC differs from service scope")
        if identity.get("parameters", {}).get("DeviceType") != "1:320":
            raise PermissionError("Service requires verified device type 1:320")
        if identity.get("software", {}).get("IFM_Software") != firmware:
            raise PermissionError("Camera firmware differs from service scope")
        return identity

    def _event(self, phase, **fields):
        self.report.update(phase=phase, **fields)
        with self.journal.open("a", encoding="utf-8") as output:
            output.write(json.dumps({"utc": utc_now(), **self.report}) + "\n")
            output.flush()
            import os
            os.fsync(output.fileno())

    def _send(self, camera, path, method, *values):
        self._event(method + "_request_sent", mutation_sent=True)
        return camera._rpc(path, method, *values)

    def _camera(self, host):
        return O2DAdapter(dict(self.adapter.config, host=host))

    def _wait(self, check, seconds):
        deadline = time.monotonic() + seconds
        last = "No verified response"
        while time.monotonic() < deadline:
            try:
                value = check()
                if value:
                    return value
            except (OSError, ValueError, xmlrpc.client.Error) as error:
                last = type(error).__name__
            time.sleep(min(.25, max(0, deadline - time.monotonic())))
        raise TimeoutError("Verification deadline exceeded: " + last)

    def _state(self, camera, firmware):
        return {"identity": self._identity(camera, firmware),
                "applications": camera._rpc(MAIN_PATH, "getApplicationList")}

    def _http(self, method, path, *, body=None, headers=None, timeout=None, port=8080):
        source = self.arguments.get("interface")
        connection = http.client.HTTPConnection(self.adapter.host, port,
            timeout=timeout or self.adapter.timeout,
            source_address=(source, 0) if source else None)
        try:
            connection.request(method, path, body=body, headers=headers or {})
            with connection.getresponse() as response:
                payload = response.read(65537)
                if response.status >= 400 or len(payload) > 65536:
                    raise OSError("Recovery HTTP response rejected")
                return payload
        finally:
            connection.close()

    def _status(self):
        status = json.loads(self._http("GET", "/getstatus.json"))
        if not {"Status", "Msg", "Error"} <= status.keys():
            raise ValueError("Invalid recovery status")
        return {key: str(status[key]) for key in ("Status", "Msg", "Error")}

    def execute(self, operation, args=None):
        args = dict(args or {})
        if operation not in OPERATIONS:
            raise ValueError("Unknown O2D service operation")
        if args.get("apply", False) is not True:
            return {"operation": operation, "apply": False, "network_access": False,
                    "requires": ["write scope: operation/model/MAC/firmware", "exclusive operator",
                                 "native prebackup", "new journal", "rollback plan"],
                    "verified_scope": "O2D542 AA / 1:320 / 1.33.30"}
        pins = self.adapter.config.get("permissions", {})
        if pins.get("write") is not True or operation not in pins.get("operations", []):
            raise PermissionError("Service operation is not explicitly authorized")
        if pins.get("firmware") != "1.33.30":
            raise PermissionError("Only firmware 1.33.30 has verified headless service evidence")
        if args.get("exclusive_operator_confirmed") is not True or not isinstance(args.get("rollback_plan"), str) or not args["rollback_plan"].strip():
            raise PermissionError("Exclusive operator confirmation and rollback plan required")
        if operation in {"service-network", "service-factory-reset", "service-temporary-address"} and args.get("physical_recovery_confirmed") is not True:
            raise PermissionError("Confirm physical recovery and a reachable recovery subnet")
        if not args.get("backup_dir") or not args.get("journal"):
            raise ValueError("backup_dir and an exclusive new journal are required")
        seconds = float(args.get("wait_seconds", 90))
        if not 0 < seconds <= 600:
            raise ValueError("wait_seconds must be in (0, 600]")
        self.arguments = args
        if operation == "service-temporary-address":
            return self._temporary(args, seconds)
        settings = None
        package = None
        if operation == "service-network":
            address = ipaddress.IPv4Address(args["address"])
            network = ipaddress.IPv4Network(f"{address}/{args['mask']}", strict=False)
            gateway = ipaddress.IPv4Address(args["gateway"])
            if address in {network.network_address, network.broadcast_address} or address.is_multicast or address.is_unspecified:
                raise ValueError("Invalid static host address")
            if int(gateway) and gateway not in network:
                raise ValueError("Gateway must be on the static subnet or zero")
            if args.get("address_available_confirmed") is not True:
                raise PermissionError("Confirm intended address is unused")
            settings = {"StaticIPv4Address": str(address), "StaticIPv4SubNetMask": str(network.netmask),
                        "StaticIPv4Gateway": str(gateway), "UseDHCP": "false"}
        if operation == "service-factory-reset":
            ipaddress.IPv4Address(args["verify_host"])
            if not isinstance(args.get("expected_factory_parameters"), dict) or not args["expected_factory_parameters"]:
                raise ValueError("Explicit expected_factory_parameters required")
        if operation == "service-firmware":
            if args.get("package_compatibility_confirmed") is not True or not args.get("expected_firmware"):
                raise PermissionError("Confirm exact hardware/package/upgrade path and expected firmware")
            ipaddress.IPv4Address(args["interface"])
            expected_hash = str(args.get("package_sha256", "")).lower()
            if not re.fullmatch(r"[0-9a-f]{64}", expected_hash):
                raise ValueError("Explicit package_sha256 required")
            package = Path(args["package"]).open("rb")
            try:
                if hashlib.file_digest(package, "sha256").hexdigest() != expected_hash:
                    raise ValueError("SWU package hash mismatch")
                package.seek(0)
                return self._execute(operation, args, seconds, settings, package)
            finally:
                package.close()
        return self._execute(operation, args, seconds, settings, package)

    def _execute(self, operation, args, seconds, settings, package):
        firmware = self.adapter.config["permissions"]["firmware"]
        before = self._state(self.adapter, firmware)
        if operation == "service-firmware" and before["identity"]["parameters"].get("IPAddressConfig") != "0":
            raise PermissionError("Firmware service requires verified persistent static IPv4 mode")
        self.journal = Path(args["journal"])
        # Never overwrite/reuse an earlier journal, including after process interruption.
        with self.journal.open("x", encoding="utf-8") as output:
            output.write(json.dumps({"utc": utc_now(), "phase": "reserved", "operation": operation}) + "\n")
        self.report = {"operation": operation, "apply": True, "outcome": "uncertain", "mutation_sent": False}
        try:
            backup = self.adapter._prebackup(args)
            self._identity(self.adapter, firmware)
            self._event("backup_complete", backup=backup["path"], before=before)
            if operation == "service-firmware":
                after = self._firmware(args, seconds, package)
            else:
                commit_attempted = False
                try:
                    with self.adapter._session(edit=True) as session:
                        if operation == "service-factory-reset":
                            commit_attempted = True
                            self._send(self.adapter, session + "edit/", "factoryReset")
                        elif operation == "service-network":
                            path = session + "edit/device/network/"
                            for key, value in settings.items():
                                self._send(self.adapter, path, "setParameter", key, value)
                            staged = self.adapter._rpc(path, "getAllParameters")
                            if any(staged.get(key) != value for key, value in settings.items()):
                                raise ValueError("Staged network readback differs")
                            commit_attempted = True
                            self._send(self.adapter, path, "saveAndActivateConfig")
                        else:
                            path = session + "edit/device/"
                            limits = self.adapter._rpc(path, "getAllParameterLimits")
                            if "0" not in limits["EthernetFieldBus"]["values"]:
                                raise ValueError("Device does not advertise fieldbus None")
                            self._send(self.adapter, path, "setParameter", "EthernetFieldBus", "0")
                            if self.adapter._rpc(path, "getParameter", "EthernetFieldBus") != "0":
                                raise ValueError("Staged fieldbus readback differs")
                            commit_attempted = True
                            self._send(self.adapter, path, "save")
                except (OSError, RuntimeError, xmlrpc.client.Error) as error:
                    self._event("request_or_cleanup_error", error_type=type(error).__name__)
                    if not commit_attempted:
                        raise
                host = settings["StaticIPv4Address"] if settings else args.get("verify_host", self.adapter.host)
                camera = self._camera(host)
                def verified():
                    state = self._state(camera, firmware)
                    params = state["identity"]["parameters"]
                    if operation == "service-network":
                        # Stored settings need an authenticated read on the network edit object.
                        with camera._session(edit=True) as session:
                            values = camera._rpc(session + "edit/device/network/", "getAllParameters")
                        if any(values.get(k) != v for k, v in settings.items()) or params.get("IPAddressConfig") != "0":
                            return None
                    elif operation == "service-profinet-disable" and params.get("EthernetFieldBus") != "0":
                        return None
                    elif operation == "service-factory-reset":
                        if state["applications"] or any(params.get(k) != v for k, v in args["expected_factory_parameters"].items()):
                            return None
                    return state
                after = self._wait(verified, seconds)
                if operation != "service-factory-reset":
                    uptime = float(after["identity"]["parameters"]["UpTime"])
                    try:
                        self._send(camera, MAIN_PATH, "reboot", 0)
                    except (OSError, xmlrpc.client.Error):
                        self._event("reboot_reply_lost")
                    def persisted():
                        state = verified()
                        return state if state and float(state["identity"]["parameters"]["UpTime"]) < uptime else None
                    after = self._wait(persisted, seconds)
                    if after["applications"] != before["applications"]:
                        raise ValueError("Application inventory changed unexpectedly")
            self._event("verified", outcome="verified", after=after)
        except Exception as error:
            self._event("stopped", error_type=type(error).__name__,
                        next_check="Read actual identity/mode/state. Do not replay, upload or reset automatically.")
            if not self.report["mutation_sent"]:
                raise
        return dict(self.report)

    def _firmware(self, args, seconds, package):
        try:
            self._event("enter_recovery_request_sent", mutation_sent=True)
            self._http("POST", MAIN_PATH.rstrip("/") + "?method=reboot&params=[1]", port=self.adapter.rpc_port)
        except (OSError, xmlrpc.client.Error):
            self._event("recovery_reply_lost")
        def idle():
            devices = discover(args["interface"], timeout=min(2, seconds))["devices"]
            matches = [d for d in devices if _mac(d["mac"]) == _mac(self.adapter.config["permissions"]["mac"])
                       and d["host"] == self.adapter.host and d["model"] == "golden"]
            if not matches:
                return None
            status = self._status()
            if status["Error"] != "0" or status["Status"] != "0":
                raise RuntimeError("Recovery is not idle; no upload sent")
            return status
        self._wait(idle, seconds)
        self._event("upload_request_sent", mutation_sent=True)
        size = package.seek(0, 2)
        package.seek(0)
        try:
            self._http("POST", "/handle_post_request", body=package,
                headers={"Content-Type": "application/octet-stream", "X_FILENAME": Path(args["package"]).name,
                         "Content-Length": str(size)}, timeout=min(seconds, 120))
        except OSError:
            self._event("upload_reply_lost")
        def terminal():
            status = self._status()
            self._event("recovery_status", recovery=status)
            if status["Error"] != "0":
                raise RuntimeError("Recovery installer error; no reboot or replay permitted")
            return status if status["Status"] == "3" else None
        self._wait(terminal, seconds)
        self._event("return_to_live_request_sent")
        try:
            self._http("POST", "/reboot_to_live")
        except OSError:
            self._event("return_to_live_reply_lost")
        after = self._wait(lambda: self._state(self._camera(self.adapter.host), args["expected_firmware"]), seconds)
        if after["applications"] != self.report["before"]["applications"]:
            raise ValueError("Application inventory changed after firmware service")
        if after["identity"]["parameters"].get("IPAddressConfig") != "0":
            raise ValueError("Persistent static IPv4 mode not verified after firmware service")
        return after


    def _temporary(self, args, seconds):
        """Recover a factory-subnet camera using a retained, pinned pre-reset export."""
        interface = ipaddress.IPv4Address(args["interface"])
        subnet = ipaddress.IPv4Network(f"{interface}/{args['interface_mask']}", strict=False)
        address = ipaddress.IPv4Address(args["address"])
        original = str(ipaddress.IPv4Address(args["original_host"]))
        if address not in subnet or address in {subnet.network_address, subnet.broadcast_address, interface}:
            raise ValueError("Temporary address must be an unused host on the selected interface subnet")
        if args.get("address_available_confirmed") is not True or args.get("arp_check_confirmed") is not True:
            raise PermissionError("Confirm address is free using discovery and an operator ARP check")
        backup = Path(args["recovery_backup_dir"])
        manifest = json.loads((backup / "manifest.json").read_text(encoding="utf-8"))
        pins = self.adapter.config["permissions"]
        identity = manifest["identity"]
        if (identity.get("model") != "O2D542" or pins.get("model") != "O2D542"
            or _mac(identity.get("mac", "")) != _mac(pins.get("mac", ""))
            or identity.get("software", {}).get("IFM_Software") != pins["firmware"]
            or identity.get("parameters", {}).get("DeviceType") != "1:320"):
            raise PermissionError("Retained native pre-reset backup does not match scoped identity")
        entry = next((f for f in manifest["files"] if f["name"] == "device.o2d5xxcfg"), None)
        if not entry:
            raise ValueError("Retained native device export required")
        archive = backup / "device.o2d5xxcfg"
        with archive.open("rb") as source:
            if hashlib.file_digest(source, "sha256").hexdigest() != entry["sha256"]:
                raise ValueError("Retained native export hash differs")
        with zipfile.ZipFile(archive) as source:
            if not source.namelist() or source.testzip() is not None:
                raise ValueError("Retained native export is corrupt")
        devices = discover(str(interface), timeout=min(2, seconds), broadcast=str(subnet.broadcast_address))["devices"]
        matches = [d for d in devices if _mac(d["mac"]) == _mac(pins["mac"])
                   and d["host"] == original and d["model"] == "O2D542"]
        if len(matches) != 1 or any(d["host"] == str(address) for d in devices):
            raise PermissionError("Original discovery identity missing/ambiguous or target address occupied")
        self.journal = Path(args["journal"])
        with self.journal.open("x", encoding="utf-8") as output:
            output.write(json.dumps({"utc": utc_now(), "phase": "reserved", "operation": "service-temporary-address"}) + "\n")
        self.report = {"operation": "service-temporary-address", "apply": True,
                       "outcome": "uncertain", "mutation_sent": False, "backup": str(backup)}
        try:
            packet = struct.pack("!IHH4sH6s", 0x1020EFCE, 3321, 0, address.packed, 0, bytes.fromhex(_mac(pins["mac"])))
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
                sock.settimeout(self.adapter.timeout)
                sock.bind((str(interface), 3321))
                self._event("temporary_address_request_sent", mutation_sent=True)
                sock.sendto(packet, (str(subnet.broadcast_address), 3321))
            def verified():
                state = self._state(self._camera(str(address)), pins["firmware"])
                return state if state["identity"]["parameters"].get("IPAddressConfig") == "3" else None
            after = self._wait(verified, seconds)
            self._event("verified", outcome="verified", after=after,
                        temporary=True, next_check="Stored discovery address may differ. Persist with service-network before reboot.")
        except Exception as error:
            self._event("stopped", error_type=type(error).__name__,
                        next_check="Read actual identity and IP mode; do not replay temporary assignment automatically.")
            if not self.report["mutation_sent"]:
                raise
        return dict(self.report)
