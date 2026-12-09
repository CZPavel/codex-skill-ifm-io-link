"""Validated operations and named-target permissions shared by CLI and MCP."""

from __future__ import annotations

import json
import math
import os
import socket
import urllib.error
import xmlrpc.client
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from common import EXIT_DEVICE, EXIT_SAFETY, EXIT_TRANSPORT, EXIT_VALIDATION, ToolError

from . import __version__, reference_path

STRING = {"type": "string", "minLength": 1}
INTEGER = {"type": "integer", "minimum": 0}
INDEX = {"type": "integer", "minimum": 1, "maximum": 255}
BOOLEAN = {"type": "boolean"}
PROPERTIES = {
    "roi": {"type": "object", "properties": {name: {"type": "number"} for name in ("center_x", "center_y", "width", "height")}, "required": ["center_x", "center_y", "width", "height"], "additionalProperties": False},
    "min_gain": {"type": "number", "minimum": 1, "maximum": 16},
    "max_gain": {"type": "number", "minimum": 1, "maximum": 16},
    "saturated_ratio": {"type": "number", "minimum": 0.000001, "maximum": 0.999999},
    "index": INDEX,
    "name": STRING,
    "path": STRING,
    "parameters": {"type": "object"},
    "imager_index": {"type": "integer", "minimum": 1, "maximum": 32},
    "image_id": {"type": "integer", "minimum": 1, "maximum": 2},
    "description": {"type": "string"},
    "backup_dir": STRING,
    "image": BOOLEAN,
    "count": {"type": "integer", "minimum": 1, "maximum": 100},
    "interval": {"type": "number", "minimum": 0, "maximum": 10},
    "duration": {"type": "number", "minimum": 0.1, "maximum": 600},
    "flags": INTEGER,
    "port": {"type": "integer", "minimum": 1, "maximum": 16},
    "port_path": STRING,
    "subindex": {"type": "integer", "minimum": 0, "maximum": 255},
    "value": {},
    "hex": STRING,
    "profile": STRING,
    "selector": STRING,
    "direction": {"type": "string", "enum": ["in", "out"]},
    "process_id": STRING,
    "mode_values": {"type": "object"},
    "product_id": STRING,
    "all": BOOLEAN,
    "language": STRING,
    "interface": STRING,
    "timeout": {"type": "number", "minimum": 0.05, "maximum": 60},
    "apply": BOOLEAN,
    "expected_master_serial": STRING,
    "expected_vendor_id": INTEGER,
    "expected_device_id": INTEGER,
    "expected_product": STRING,
    "confirm_product": STRING,
    "backup_file": STRING,
    "restore_file": STRING,
    "confirm_maintenance_window": BOOLEAN,
    "confirm_no_fieldbus_owner": BOOLEAN,
    "mode_value": {"type": "array", "items": STRING},
    "parameters_to_read": {"type": "array", "items": {
        "type": "object", "properties": {
            "index": {"type": "integer", "minimum": 0, "maximum": 65535},
            "subindex": {"type": "integer", "minimum": 0, "maximum": 255},
        }, "required": ["index"], "additionalProperties": False,
    }},
}

# Each public operation has a closed argument schema. Backend-specific checks
# (IODD access, export format, parameter limits and identity) stay in the adapter.
OPERATION_ARGUMENTS = {
    "identity": (), "capabilities": (), "diagnostics": (), "doctor": ("interface",),
    "master-identity": (), "api-identity": (), "discover": (),
    "pdin": ("port", "port_path", "profile", "selector", "mode_values"),
    "pdout": ("port", "port_path"),
    "isdu-read": ("index", "subindex", "port", "port_path", "profile"),
    "isdu-write": ("index", "subindex", "value", "hex", "port", "port_path", "profile", "selector", "path"),
    "pdout-write": ("hex", "value", "port", "port_path", "profile", "selector", "path", "process_id"),
    "watch": ("count", "interval", "port", "port_path", "profile", "selector"),
    "backup": ("path", "port", "port_path", "index", "subindex", "profile", "parameters_to_read"),
    "restore": ("path", "flags", "profile", "selector", "backup_file"),
    "applications": (), "application-read": ("index",),
    "application-copy": ("index", "name", "description"), "application-activate": ("index",),
    "application-delete": ("index",),
    "application-set": ("index", "parameters", "imager_index"),
    "application-auto-imager": ("index", "imager_index", "roi", "min_gain", "max_gain", "saturated_ratio", "duration"),
    "application-import": ("path",),
    "trigger": ("image", "image_id"), "result": (), "image": ("image_id",),
    "monitor": ("count", "interval", "duration", "image", "image_id"),
    "decode": ("profile", "selector", "hex", "direction", "process_id", "mode_values"),
    "iodd": ("path", "product_id", "all", "language"),
    "network-discover": ("interface", "timeout"),
    "targets": (),
}
REQUIRED_ARGUMENTS = {
    "isdu-read": ("index",), "isdu-write": ("index",),
    "backup": ("path",), "restore": ("path",),
    "application-read": ("index",), "application-copy": ("index", "name"),
    "application-activate": ("index",), "application-delete": ("index",),
    "application-set": ("index", "parameters"), "application-auto-imager": ("index", "roi"), "application-import": ("path",),
    "decode": ("selector", "hex"), "iodd": ("path",),
    "network-discover": ("interface",),
}
MUTATIONS = frozenset({
    "isdu-write", "pdout-write", "restore", "application-copy",
    "application-activate", "application-delete", "application-set",
    "application-import", "application-auto-imager", "trigger", "monitor",
})
OFFLINE_OPERATIONS = frozenset({"targets", "decode", "iodd", "network-discover"})


def argument_schema(operation: str) -> dict[str, Any]:
    properties = {name: dict(PROPERTIES[name]) for name in OPERATION_ARGUMENTS[operation]}
    if operation in MUTATIONS:
        properties["apply"] = BOOLEAN
        properties["backup_dir"] = STRING
    if operation in {"isdu-write", "pdout-write", "restore"}:
        for name in ("expected_master_serial", "expected_vendor_id", "expected_device_id", "expected_product", "confirm_product", "backup_file", "confirm_maintenance_window", "confirm_no_fieldbus_owner", "mode_value"):
            properties[name] = dict(PROPERTIES[name])
    if operation in {"isdu-read", "isdu-write", "backup"}:
        properties["index"] = {"type": "integer", "minimum": 0, "maximum": 65535}
    return {
        "type": "object", "properties": properties,
        "required": list(REQUIRED_ARGUMENTS.get(operation, ())),
        "additionalProperties": False,
    }


def validate(value: Any, schema: dict[str, Any], location: str = "arguments") -> None:
    """Validate the bounded schema subset used by this server, without dependencies."""
    expected = schema.get("type")
    types = {"object": dict, "array": list, "string": str, "integer": int, "number": (int, float), "boolean": bool}
    if expected and (not isinstance(value, types[expected]) or expected in {"integer", "number"} and isinstance(value, bool)):
        raise ToolError(f"{location} must be {expected}")
    if expected == "object":
        properties = schema.get("properties")
        for key in schema.get("required", ()):
            if key not in value:
                raise ToolError(f"{location}.{key} is required")
        if properties is not None:
            for key, item in value.items():
                if key not in properties:
                    if schema.get("additionalProperties") is False:
                        raise ToolError(f"Unknown {location} field: {key}")
                else:
                    validate(item, properties[key], f"{location}.{key}")
    if expected == "string" and len(value) < schema.get("minLength", 0):
        raise ToolError(f"{location} must not be empty")
    if expected == "array":
        for index, item in enumerate(value):
            validate(item, schema.get("items", {}), f"{location}[{index}]")
    if expected in {"integer", "number"}:
        if not math.isfinite(value) or value < schema.get("minimum", value) or value > schema.get("maximum", value):
            raise ToolError(f"{location} is outside the permitted range")
    if "enum" in schema and value not in schema["enum"]:
        raise ToolError(f"{location} has an unsupported value")


def default_config_path() -> Path:
    if os.environ.get("IFM_CONFIG"):
        return Path(os.environ["IFM_CONFIG"]).expanduser()
    base = Path(os.environ.get("APPDATA", Path.home() / ".config"))
    return base / "ifm-connector" / "config.json"


def load_config(path: str | Path | None = None) -> dict[str, Any]:
    explicit = path is not None or bool(os.environ.get("IFM_CONFIG"))
    config_path = Path(path).expanduser() if path is not None else default_config_path()
    if not config_path.is_file() and not explicit:
        return {"targets": {}}
    try:
        config = json.loads(config_path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        raise ToolError(f"Cannot load target configuration: {exc}") from exc
    if not isinstance(config, dict) or not isinstance(config.get("targets"), dict):
        raise ToolError("Configuration requires a targets object")
    if "default_target" in config and (not isinstance(config["default_target"], str) or config["default_target"] not in config["targets"]):
        raise ToolError("default_target must name a configured target")
    mcp = config.get("mcp", {})
    validate(mcp, {"type": "object"}, "mcp")
    for field in ("read_roots", "write_roots"):
        roots = mcp.get(field, [])
        validate(roots, {"type": "array", "items": STRING}, f"mcp.{field}")
        mcp[field] = [str((config_path.resolve().parent / Path(root).expanduser()).resolve()) for root in roots]
    if mcp:
        config["mcp"] = mcp
    for name, target in config["targets"].items():
        if not isinstance(name, str) or not name or not isinstance(target, dict):
            raise ToolError("Target names and configurations must be nonempty strings and objects")
        if target.get("backend") not in {"iot", "o2d"}:
            raise ToolError(f"Target {name!r} has an unsupported backend")
        endpoint = "base_url" if target["backend"] == "iot" else "host"
        validate(target.get(endpoint), STRING, f"targets.{name}.{endpoint}")
        timeout = target.get("timeout", 5)
        validate(timeout, {"type": "number", "minimum": 0.05, "maximum": 60}, f"targets.{name}.timeout")
        permissions = target.get("permissions", {})
        if not isinstance(permissions, dict) or not isinstance(permissions.get("write", False), bool):
            raise ToolError(f"Target {name!r} has invalid permissions")
        operations = permissions.get("operations", [])
        if not isinstance(operations, list) or not all(isinstance(item, str) and item in MUTATIONS for item in operations):
            raise ToolError(f"Target {name!r} permissions.operations must list supported mutations")
        for field in ("model", "serial", "mac"):
            if field in permissions:
                validate(permissions[field], STRING, f"targets.{name}.permissions.{field}")
        for field in ("profile", "ca_file", "backup_dir"):
            if field in target:
                candidate = Path(target[field]).expanduser()
                target[field] = str(candidate if candidate.is_absolute() else config_path.resolve().parent / candidate)
    return config


class ConnectorService:
    def __init__(self, config: dict[str, Any] | None = None):
        self.config = config if config is not None else {"targets": {}}

    def target(self, name: str | None) -> tuple[str, dict[str, Any]]:
        name = name or self.config.get("default_target")
        if not name or name not in self.config.get("targets", {}):
            raise ToolError("Select a configured target with --target or default_target")
        return name, self.config["targets"][name]

    @staticmethod
    def adapter(config: dict[str, Any]):
        if config.get("backend") == "iot":
            from .iot import IoTAdapter
            return IoTAdapter(config)
        if config.get("backend") == "o2d":
            from .vision import O2DAdapter
            return O2DAdapter(config)
        raise ToolError("Unsupported target backend")

    @staticmethod
    def check_permission(operation: str, config: dict[str, Any]) -> None:
        permissions = config.get("permissions", {})
        if permissions.get("write") is not True or operation not in permissions.get("operations", []):
            raise ToolError(f"Applied {operation} is not authorized for this target", EXIT_SAFETY)
        if config.get("backend") == "iot" and not permissions.get("serial"):
            raise ToolError("Applied IoT operations require a configured master serial identity pin", EXIT_SAFETY)
        if not permissions.get("model") or not (permissions.get("serial") or permissions.get("mac")):
            raise ToolError("Applied operations require a configured model and serial/MAC identity pin", EXIT_SAFETY)

    def scoped_paths(self, operation: str, target: str | None, arguments: dict[str, Any]) -> None:
        """Keep MCP file access inside roots selected by trusted local configuration."""
        config = self.target(target)[1] if operation not in OFFLINE_OPERATIONS else {}
        policy = self.config.get("mcp", {})
        read_roots = [Path(root).expanduser().resolve() for root in policy.get("read_roots", [])]
        write_roots = [Path(root).expanduser().resolve() for root in policy.get("write_roots", [])]
        if config.get("backup_dir"):
            root = Path(config["backup_dir"]).expanduser().resolve()
            read_roots.append(root)
            write_roots.append(root)
        fields = {"profile": "read", "backup_file": "write", "backup_dir": "write"}
        if operation in {"iodd", "restore", "application-import"}:
            fields["path"] = "read"
        elif operation in {"backup", "isdu-write", "pdout-write"}:
            fields["path"] = "write"
        for field, mode in fields.items():
            if field not in arguments:
                continue
            roots = write_roots if mode == "write" else read_roots
            candidate = Path(arguments[field]).expanduser()
            if not candidate.is_absolute():
                if not roots:
                    raise ToolError(f"MCP {field} requires an absolute path inside a configured {mode}_roots directory", EXIT_SAFETY)
                candidate = roots[0] / candidate
            candidate = candidate.resolve()
            exact_profiles = {reference_path("device-profiles.json").resolve()}
            if config.get("profile"):
                exact_profiles.add(Path(config["profile"]).expanduser().resolve())
            profile_allowed = field == "profile" and candidate in exact_profiles
            if not profile_allowed and not any(candidate.is_relative_to(root) for root in roots):
                raise ToolError(f"MCP {field} is outside the configured {mode}_roots directories and target backup_dir", EXIT_SAFETY)
            arguments[field] = str(candidate)

    def execute(self, operation: str, target: str | None = None, arguments: dict[str, Any] | None = None, *, mcp: bool = False) -> dict[str, Any]:
        if operation not in OPERATION_ARGUMENTS:
            raise ToolError(f"Unsupported operation: {operation}")
        if arguments is not None and not isinstance(arguments, dict):
            raise ToolError("arguments must be an object")
        arguments = dict(arguments or {})
        try:
            json.dumps(arguments, allow_nan=False)
        except (ValueError, TypeError) as exc:
            raise ToolError("Arguments must contain finite JSON values") from exc
        validate(arguments, argument_schema(operation))
        if mcp:
            self.scoped_paths(operation, target, arguments)
        if operation in {"isdu-write", "pdout-write"} and ("hex" in arguments) == ("value" in arguments):
            raise ToolError("Supply exactly one of hex or value")
        if operation in {"watch", "monitor"} and arguments.get("count", 20) * arguments.get("interval", 0.1) > 600:
            raise ToolError("Monitoring is limited to 600 seconds")
        if operation in OFFLINE_OPERATIONS:
            data = self.offline(operation, arguments)
            source = "offline" if operation != "network-discover" else "live"
            return self.result(operation, target, source, data)
        name, config = self.target(target)
        if operation in MUTATIONS and arguments.get("apply", False):
            self.check_permission(operation, config)
        config = dict(config)
        for field in ("port", "port_path"):
            if field in arguments:
                if field in config and arguments[field] != config[field]:
                    raise ToolError(f"{field} differs from the configured target", EXIT_SAFETY)
                config[field] = arguments.pop(field)
        if config["backend"] == "iot":
            if operation == "backup":
                arguments["backup_file"] = arguments.pop("path")
                arguments["parameters"] = arguments.pop("parameters_to_read", [])
                if "index" in arguments:
                    arguments["parameters"].append({"index": arguments.pop("index"), "subindex": arguments.pop("subindex", 0)})
            if operation == "restore":
                arguments["restore_file"] = arguments.pop("path")
            if operation in {"isdu-write", "pdout-write"}:
                if "hex" in arguments:
                    arguments["value"] = arguments.pop("hex")
                if "path" in arguments:
                    arguments["backup_file"] = arguments.pop("path")
        adapter = self.adapter(config)
        if operation == "capabilities":
            data = adapter.capabilities()
        else:
            data = adapter.execute(operation, arguments)
        source = config.get("source", config.get("provenance", "live"))
        return self.result(operation, name, source, data)

    @staticmethod
    def result(operation: str, target: str | None, source: str, data: Any) -> dict[str, Any]:
        return {
            "ok": True, "operation": operation, "target": target,
            "source": source, "received_at": datetime.now(timezone.utc).isoformat(),
            "timestamp_origin": "connector-host", "data": data,
        }

    def offline(self, operation: str, arguments: dict[str, Any]) -> Any:
        if operation == "targets":
            return {"targets": [{"name": name, "backend": item["backend"], "write": item.get("permissions", {}).get("write", False)} for name, item in self.config.get("targets", {}).items()], "version": __version__}
        if operation == "decode":
            from decode_process_data import decode, select_profile
            profile_path = Path(arguments.get("profile") or reference_path("device-profiles.json"))
            profile = select_profile(json.loads(profile_path.read_text(encoding="utf-8")), arguments["selector"])
            return {"identity": profile.get("identity"), "decoded": decode(profile, arguments["hex"], direction=arguments.get("direction", "in"), process_id=arguments.get("process_id"), mode_values=arguments.get("mode_values"))}
        if operation == "network-discover":
            from .vision import discover
            return discover(arguments["interface"], timeout=arguments.get("timeout", 2))
        if operation == "iodd":
            from inspect_iodd import build_profiles, load_candidates
            candidates = load_candidates(Path(arguments["path"]))
            profiles = []
            for candidate in candidates:
                localized = candidate.localized.get(arguments.get("language"))
                profiles.extend(build_profiles(candidate.content, candidate.name, localized=localized))
            if arguments.get("product_id"):
                profiles = [profile for profile in profiles if profile["identity"]["product_id"] == arguments["product_id"]]
            if not profiles:
                raise ToolError("No matching IODD profile")
            if len(profiles) > 1 and not arguments.get("all") and not arguments.get("product_id"):
                raise ToolError("Multiple IODD variants require product_id or all=true")
            return {"profiles": profiles}
        raise ToolError(f"Unsupported offline operation: {operation}")


def error_result(operation: str, exc: Exception, target: str | None = None) -> tuple[dict[str, Any], int]:
    if isinstance(exc, ToolError):
        code = exc.exit_code
    elif isinstance(exc, PermissionError):
        code = EXIT_SAFETY
    elif isinstance(exc, (TimeoutError, socket.timeout, ConnectionError, urllib.error.URLError)):
        code = EXIT_TRANSPORT
    elif isinstance(exc, xmlrpc.client.Fault):
        code = EXIT_DEVICE
    else:
        code = EXIT_VALIDATION
    details = {"message": str(exc), "exit_code": code}
    if getattr(exc, "__notes__", None):
        details["notes"] = list(exc.__notes__)
    if getattr(exc, "operation_context", None):
        details.update(exc.operation_context)
    return {"ok": False, "operation": operation, "target": target, "error": details, "data": None}, code
