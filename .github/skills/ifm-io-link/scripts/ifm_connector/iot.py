"""Shared IoT Core operations built on the existing guarded transport."""
from __future__ import annotations

import argparse
import json
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from common import EXIT_DEVICE, EXIT_SAFETY, ToolError
from decode_process_data import decode
from . import reference_path
from .al1590 import AL1590, OPERATIONS as AL1590_OPERATIONS
import ifm_iot_core_client as legacy

PROFILE_PATH = reference_path("device-profiles.json")
READ_OPERATIONS = ["identity", "master-identity", "api-identity", "discover", "diagnostics",
                   "pdin", "pdout", "isdu-read", "decode", "watch", "backup"]
WRITE_OPERATIONS = ["isdu-write", "pdout-write", "restore"]


class IoTAdapter:
    def __init__(self, config: dict[str, Any]):
        self.config = dict(config)
        self.port = config.get("port", 1)
        if isinstance(self.port, bool) or not isinstance(self.port, int):
            raise ToolError("port must be an integer")
        legacy.validate_port(self.port)
        timeout = config.get("timeout", 5.0)
        if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or not 0 < timeout <= 120:
            raise ToolError("timeout must be between 0 and 120 seconds")
        self.client = legacy.IoTCoreClient(
            config["base_url"], timeout,
            ca_file=Path(config["ca_file"]) if config.get("ca_file") else None,
            auth_mode=config.get("auth_mode", "none"), code_format=config.get("code_format", "auto"),
            **{name: config[name] for name in (
                "auth_env", "tls_leaf_sha256", "connect_address", "source_ip", "interface_index"
            ) if name in config},
        )

    def capabilities(self) -> dict[str, Any]:
        operations = READ_OPERATIONS + WRITE_OPERATIONS + ["doctor"]
        if self.config.get("permissions", {}).get("model") == "AL1590":
            operations.extend(sorted(AL1590_OPERATIONS))
        return {"backend": "iot", "operations": operations,
                "network_discovery": False, "service_discovery": True,
                "restore_scope": "Writable ISDU parameter or nonconditional PDOut mutation backups; snapshots are evidence only",
                "writes_require": ["permissions.write", "permissions.operations", "apply", "exact master and sensor identity",
                                   "exclusive backup", "maintenance window", "no fieldbus owner"],
                "limits": ["Known endpoint required", "No PROFINET controller simulation",
                           "Device timestamp and sample counter depend on returned data"]}

    def identity(self) -> dict[str, Any]:
        return legacy.read_identity(self.client, self.port, self._discovery())

    def master_identity_al1590(self) -> dict[str, Any]:
        return AL1590(self.client, self.config).identity()

    def _doctor(self) -> dict[str, Any]:
        response = self.client.direct_get("/getidentity", public_identity=True)
        security = response.get("data", {}).get("security", {})
        state = security.get("passwordstatus")
        status = {
            "base_url": self.client.base_url, "transport": "https" if self.client.base_url.startswith("https:") else "http",
            "connect_address": self.config.get("connect_address"), "interface_index": self.config.get("interface_index"),
            "authentication": self.client.auth_mode, "security": security,
            "requirement": "password_change_required" if state == "must_change" else state,
        }
        if state != "must_change" and self.client.auth_mode != "none":
            status["tree_access"] = self.client.call("gettree").get("code") in (200, "200")
        return status

    def _discovery(self) -> dict[str, Any]:
        return legacy.discover_services(self.client, self.port, self.config.get("port_path"))

    def _profile(self, arguments: dict[str, Any]) -> dict[str, Any]:
        selector = arguments.get("selector", self.config.get("selector"))
        if not selector:
            raise ToolError("An exact profile selector is required")
        return legacy.load_selected_profile(Path(arguments.get("profile", self.config.get("profile", PROFILE_PATH))), selector)

    def _read_process(self, direction: str, arguments: dict[str, Any]) -> dict[str, Any]:
        discovery = self._discovery()
        identity = legacy.read_identity(self.client, self.port, discovery)
        response = self.client.call(legacy.require_service(discovery, "pdin_read" if direction == "in" else "pdout_read"))
        raw = legacy.normalize_response_hex(response)
        metadata = response.get("data", {})
        valid = metadata.get("valid") if isinstance(metadata, dict) else None
        result = {"identity": identity, "port": self.port, "raw": response, "raw_hex": raw,
                  "valid": valid, "validity_origin": "device" if valid is not None else "unreported",
                  "timestamp": datetime.now(timezone.utc).isoformat(), "timestamp_origin": "host_receive",
                  "counter": metadata.get("counter") if isinstance(metadata, dict) else None,
                  "provenance": self.config.get("provenance", self.config.get("source", "live")), "decoded": None}
        if arguments.get("selector", self.config.get("selector")):
            profile = self._profile(arguments)
            expected = {key: profile["identity"][key] for key in ("vendor_id", "device_id", "product_id")}
            if expected != identity:
                raise ToolError("Profile identity does not match the connected sensor", EXIT_SAFETY)
            process = legacy.select_process(profile, direction, arguments.get("process_id"), arguments.get("mode_values"))
            if process.get("condition"):
                legacy.verify_live_process_condition(self.client, legacy.require_service(discovery, "isdu_read"), profile, process)
            result["decoded"] = decode(profile, raw, direction=direction, process_id=arguments.get("process_id"),
                                       mode_values=arguments.get("mode_values"))
        return result

    def _legacy_args(self, operation: str, arguments: dict[str, Any]) -> argparse.Namespace:
        values = {"base_url": self.config["base_url"], "timeout": self.client.timeout,
                  "port": self.port, "port_path": self.config.get("port_path"),
                  "ca_file": Path(self.config["ca_file"]) if self.config.get("ca_file") else None,
                  "auth_mode": self.config.get("auth_mode", "none"), "code_format": self.config.get("code_format", "auto"),
                  "command": operation, "profile": Path(arguments.get("profile", self.config.get("profile", PROFILE_PATH))),
                  "selector": arguments.get("selector", self.config.get("selector")), "apply": False,
                  "expected_vendor_id": None, "expected_device_id": None, "expected_product": None,
                  "expected_master_serial": None, "confirm_product": None, "backup_file": None,
                  "confirm_maintenance_window": False, "confirm_no_fieldbus_owner": False,
                  "subindex": 0, "mode_value": [], "process_id": None, "data": None}
        values.update(arguments)
        for name in ("base_url", "timeout", "port", "port_path", "ca_file", "auth_mode", "code_format"):
            if name in arguments:
                raise ToolError(f"Transport setting must be supplied by target configuration: {name}", EXIT_SAFETY)
        values["command"] = operation
        values["profile"] = Path(values["profile"])
        if values.get("backup_file"):
            values["backup_file"] = Path(values["backup_file"])
        return argparse.Namespace(**values)

    def _write(self, operation: str, arguments: dict[str, Any]) -> dict[str, Any]:
        requested_operation = operation
        if operation == "restore":
            backup_path = arguments.get("restore_file")
            if not backup_path:
                raise ToolError("restore_file is required")
            backup = json.loads(Path(backup_path).read_text(encoding="utf-8"))
            operation = backup.get("operation")
            if operation not in {"isdu-write", "pdout-write"} or not backup.get("readable_original_state"):
                raise ToolError("Backup has no restorable parameter/output value", EXIT_SAFETY)
            if operation == "pdout-write":
                profile = self._profile(arguments)
                if any(process.get("direction") == "out" and process.get("condition")
                       for process in profile.get("process_data", [])):
                    raise ToolError("Conditional PDOut restore is unsupported because backups do not bind the original process map and selector state", EXIT_SAFETY)
            original = backup["identity"]
            if original.get("port") != self.port:
                raise ToolError("Backup belongs to a different port", EXIT_SAFETY)
            arguments = {**arguments, "expected_master_serial": original["master"]["serial_number"],
                         "expected_vendor_id": original["vendor_id"], "expected_device_id": original["device_id"],
                         "expected_product": original["product_id"], "confirm_product": original["product_id"],
                         "value": legacy.normalize_response_hex(backup["before"])}
            if operation == "isdu-write":
                request = backup["intended_request"]["data"]
                arguments.update(index=request["index"], subindex=request["subindex"])
        args = self._legacy_args(operation, arguments)
        if args.apply:
            permissions = self.config.get("permissions", {})
            if permissions.get("write") is not True:
                raise ToolError("Target is read-only", EXIT_SAFETY)
            allowed = permissions.get("operations", [])
            if not isinstance(allowed, list) or requested_operation not in allowed:
                raise ToolError("Operation is outside target permissions", EXIT_SAFETY)
            serial = permissions.get("serial")
            if not isinstance(serial, str) or not serial.strip():
                raise ToolError("IoT writes require a configured master serial pin; MAC-only binding is unsupported", EXIT_SAFETY)
            if serial != args.expected_master_serial:
                raise ToolError("Master serial is outside target permissions", EXIT_SAFETY)
            model = permissions.get("model")
            if not isinstance(model, str) or not model.strip():
                raise ToolError("IoT writes require a configured master model pin", EXIT_SAFETY)
            master = legacy.read_master_identity(self.client, self._discovery())["identity"]
            if master.get("product_id") != model:
                raise ToolError("Master model is outside target permissions", EXIT_SAFETY)
        return legacy.execute(args, client=self.client)

    def execute(self, operation: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        arguments = dict(arguments or {})
        if operation in AL1590_OPERATIONS:
            return AL1590(self.client, self.config).execute(operation, arguments)
        if operation == "doctor":
            return self._doctor()
        if operation in WRITE_OPERATIONS:
            return self._write(operation, arguments)
        if operation == "capabilities":
            return self.capabilities()
        if operation == "diagnostics":
            if self.config.get("permissions", {}).get("model") == "AL1590":
                return AL1590(self.client, self.config).diagnostic()
            discovery = self._discovery()
            return {"master": legacy.read_master_identity(self.client, discovery),
                    "port": self.port, "discovery": discovery,
                    "provenance": self.config.get("provenance", self.config.get("source", "live"))}
        if operation in {"pdin", "pdout"}:
            return self._read_process("in" if operation == "pdin" else "out", arguments)
        if operation == "decode":
            return decode(self._profile(arguments), arguments["raw_hex"], direction=arguments.get("direction", "in"),
                          process_id=arguments.get("process_id"), mode_values=arguments.get("mode_values"))
        if operation == "watch":
            count, interval = arguments.get("count", 20), arguments.get("interval", 0.1)
            if isinstance(count, bool) or not isinstance(count, int) or not 1 <= count <= 1000:
                raise ToolError("count must be an integer between 1 and 1000")
            if isinstance(interval, bool) or not isinstance(interval, (int, float)) or not 0 <= interval <= 10 or count * interval > 600:
                raise ToolError("watch is limited to 600 seconds with intervals from 0 to 10 seconds")
            samples = []
            for index in range(count):
                try:
                    samples.append({"ok": True, "data": self._read_process("in", arguments)})
                except ToolError as exc:
                    samples.append({"ok": False, "data": None, "valid": False, "error": exc.message,
                                    "timestamp": datetime.now(timezone.utc).isoformat()})
                if index + 1 < count:
                    time.sleep(interval)
            return {"samples": samples, "count": count, "errors": sum(not x["ok"] for x in samples)}
        if operation == "backup":
            path = Path(arguments["backup_file"])
            discovery = self._discovery()
            identity = {"master": legacy.read_master_identity(self.client, discovery)["identity"],
                        **legacy.read_identity(self.client, self.port, discovery), "port": self.port}
            before = {"pdin": self._read_process("in", arguments), "parameters": []}
            for parameter in arguments.get("parameters", []):
                before["parameters"].append({**parameter, "response": self.client.call(
                    legacy.require_service(discovery, "isdu_read"), parameter)})
            legacy.save_backup(path, identity=identity, operation="snapshot", before=before,
                               intended_request=None, rollback="Restore individual writable parameters using guarded isdu-write.")
            return {"backup_file": str(path), "identity": identity, "scope": ["identity", "pdin", "requested parameters"],
                    "restore_verified": False}
        if operation not in {"identity", "master-identity", "api-identity", "discover", "tree", "get", "call", "isdu-read"}:
            raise ToolError(f"Unsupported IoT operation: {operation}")
        return legacy.execute(self._legacy_args(operation, arguments), client=self.client)
