"""Observed AL1590 IoT Core services and bounded configuration."""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import ifm_iot_core_client as core
from common import EXIT_DEVICE, EXIT_SAFETY, EXIT_TRANSPORT, ToolError

IDENTITY = {
    "product_id": "deviceinfo/productcode", "serial_number": "deviceinfo/serialnumber",
    "mac": "network/br0/macaddress", "firmware": "software/firmware/version",
}
OBSERVED = {
    "application_tag": "devicetag/applicationtag",
    "node_red_status": "application/node-red/status", "node_red_version": "application/node-red/version",
    "device_time_ms": "devicesettings/systemtime/datetime", "timezone": "devicesettings/systemtime/timezone",
    "ntp_status": "application/ntp/status", "avahi_status": "application/avahi/status",
}
HEALTH_RESOURCES = (
    "devicestatus/operatingstate", "devicestatus/operatinghours",
    *(f"devicestatus/temperature/{sensor}{suffix}"
      for sensor in ("cpu", "emmc", "power5V", "board") for suffix in ("", "/unit")),
    "processdatamaster/voltage", "processdatamaster/voltage/unit",
    "processdatamaster/current", "processdatamaster/current/unit",
    "processdatamaster/supervisionstatus", "processdatamaster/supervisionstatus_ua",
    "fieldbussetup/fieldbustype", "fieldbussetup/connectionstatus",
    "connections/mqttclient/status", "connections/mqttcommandchannel/status", "connections/opcua_server/status",
)
PORT_HEALTH_RESOURCES = tuple(
    f"iolinkmaster/port[{port}]/{name}" for port in range(1, 9)
    for name in ("mode", "comspeed", "mastercycletime_actual", "portevent", "iolinkdevice/status", "iolinkdevice/pdin")
)
OPERATIONS = {
    "master-config-read", "master-config-export", "master-config-set", "master-config-restore",
}


def _mac(value: Any) -> str:
    return value.replace(":", "").replace("-", "").lower() if isinstance(value, str) else ""


class AL1590:
    def __init__(self, client: core.IoTCoreClient, config: dict[str, Any]):
        self.client, self.config = client, config
        root = client.call("gettree").get("data")
        name = root.get("identifier") if isinstance(root, dict) else None
        if not isinstance(name, str) or not re.fullmatch(r"ifm-AL1590-\d+", name) or root.get("type") != "device":
            raise ToolError("AL1590 namespace was not confirmed in the live IoT Core tree", EXIT_SAFETY)
        self.name = name
        self.services = set()
        pending = [root]
        while pending:
            node = pending.pop()
            if not isinstance(node, dict):
                continue
            adr = node.get("adr")
            if node.get("type") == "service" and isinstance(adr, str) and adr.startswith(name + "/"):
                self.services.add(adr)
            pending.extend(node.get("subs", []))

    def _service(self, relative: str) -> str:
        address = f"{self.name}/{relative}"
        if address not in self.services:
            raise ToolError("AL1590 service is absent from the live tree", EXIT_SAFETY, {"service": relative})
        return address

    def _read(self, relative: str) -> dict[str, Any]:
        response = self.client.call(self._service(relative + "/getdata"))
        data = response.get("data")
        if not isinstance(data, dict) or "value" not in data:
            raise ToolError("AL1590 read returned no value field", EXIT_DEVICE, {"resource": relative})
        return data

    def identity(self) -> dict[str, Any]:
        return {key: self._read(path)["value"] for key, path in IDENTITY.items()}

    def configuration(self) -> dict[str, Any]:
        return {key: self._read(path) for key, path in OBSERVED.items()
                if f"{self.name}/{path}/getdata" in self.services}

    def diagnostic(self) -> dict[str, Any]:
        return {"identity": self.identity(), "configuration": self.configuration(),
                "services": sorted(address.removeprefix(self.name + "/") for address in self.services),
                "health_snapshot": self.health_snapshot()}

    def health_snapshot(self) -> dict[str, Any]:
        requested = HEALTH_RESOURCES + PORT_HEALTH_RESOURCES
        prefix = self.name + "/"
        ready = [path for path in requested if f"{prefix}{path}/getdata" in self.services]
        samples, failures = {}, []
        for offset in range(0, len(ready), 20):
            batch = ready[offset:offset + 20]
            try:
                reply = self.client.call("/getdatamulti", {"datatosend": [prefix + path for path in batch]})
                values = reply.get("data")
                if not isinstance(values, dict):
                    raise ToolError("AL1590 health batch returned no address map", EXIT_DEVICE)
            except ToolError as exc:
                failures.append({"paths": batch, "error": exc.message})
                continue
            observed = datetime.now(timezone.utc).isoformat()
            for path in batch:
                entry = values.get(prefix + path)
                if not isinstance(entry, dict):
                    failures.append({"paths": [path], "error": "Address absent from AL1590 health response"})
                    continue
                code = entry.get("code")
                samples[path] = {
                    "value": entry.get("data") if code in (200, "200") else None,
                    "iot_code": code, "device_timestamp": entry.get("timestamp"),
                    "host_received_at": observed,
                }
        return {"samples": samples, "not_advertised": sorted(set(requested) - set(ready)), "read_errors": failures}

    def _require_write(self, operation: str, identity: dict[str, Any], args: dict[str, Any]) -> None:
        permissions = self.config.get("permissions", {})
        if (permissions.get("write") is not True or operation not in permissions.get("operations", [])
                or identity["product_id"] != "AL1590" or identity["firmware"] != "1.7.0.2"
                or permissions.get("model") != identity["product_id"]
                or not permissions.get("serial") or permissions["serial"] != identity["serial_number"]
                or not re.fullmatch(r"[a-f0-9]{12}", _mac(permissions.get("mac")))
                or _mac(permissions.get("mac")) != _mac(identity["mac"])
                or not self.client.base_url.startswith("https://")
                or args.get("confirm_maintenance_window") is not True):
            raise ToolError("AL1590 tag mutation requires dedicated permissions, verified HTTPS, exact identity and a confirmed maintenance window", EXIT_SAFETY)

    @staticmethod
    def _value(value: Any) -> str | None:
        if value is not None and (not isinstance(value, str) or len(value) > 32
                                  or any(ord(char) < 32 or ord(char) > 126 for char in value)):
            raise ToolError("Application tag must be null or at most 32 printable ASCII characters")
        return value

    def execute(self, operation: str, args: dict[str, Any]) -> dict[str, Any]:
        if operation not in OPERATIONS:
            raise ToolError("Unsupported AL1590 configuration operation")
        identity = self.identity()
        if operation in {"master-config-read", "master-config-export"}:
            snapshot = {"identity": identity, "configuration": self.configuration(), "scope": sorted(OBSERVED)}
            if operation == "master-config-export":
                path = Path(args["backup_file"])
                core.save_backup(path, identity=identity, operation=operation, before=snapshot,
                                 intended_request=None, rollback="Read-only snapshot of observed fields.",
                                 readable_original_state=False)
                snapshot["backup_file"] = str(path)
            return snapshot

        relative = OBSERVED["application_tag"]
        service = self._service(relative + "/setdata")
        path = Path(args["backup_file"])
        baseline = self._read(relative)["value"]
        if operation == "master-config-restore":
            saved = json.loads(path.read_text(encoding="utf-8"))
            intent = saved.get("intended_request")
            if (saved.get("operation") != "master-config-set" or saved.get("identity") != identity
                    or not isinstance(intent, dict) or intent.get("service") != service
                    or "before" not in saved or "value" not in intent):
                raise ToolError("Backup does not match the confirmed AL1590 application tag", EXIT_SAFETY)
            value = self._value(saved["before"])
            if baseline not in (intent["value"], value):
                raise ToolError("Application tag changed since the backed-up operation", EXIT_SAFETY)
        else:
            value = self._value(args["value"])
        result = {"identity": identity, "service": service, "before": baseline,
                  "intended_value": value, "backup_file": str(path), "applied": False}
        if args.get("apply") is not True:
            return {**result, "dry_run": True}
        self._require_write(operation, identity, args)
        if baseline == value:
            return {**result, "verified": True, "after": baseline}
        if operation == "master-config-set":
            self._value(baseline)
            core.save_backup(path, identity=identity, operation=operation, before=baseline,
                             intended_request={"service": service, "value": value},
                             rollback="Run master-config-restore with this backup file.")
        outcome = None
        try:
            outcome = self.client.call(service, {"value": value}, mutation=True,
                                       _authorization=core._MASTER_TAG_MUTATION)["code"]
        except ToolError as exc:
            if exc.exit_code != EXIT_TRANSPORT:
                raise
        try:
            after = self._read(relative)["value"]
        except ToolError as exc:
            raise ToolError("AL1590 write was attempted once and readback failed", EXIT_DEVICE,
                            {**result, "outcome": "unknown", "iot_code": outcome}) from exc
        if after != value:
            raise ToolError("AL1590 tag readback differs from the intended value", EXIT_DEVICE,
                            {**result, "after": after, "outcome": "unconfirmed", "iot_code": outcome})
        if operation == "master-config-set":
            core.finish_backup(path, after=after, verified=True)
        return {**result, "applied": True, "verified": True, "after": after, "iot_code": outcome,
                "reply_missing": outcome is None}
