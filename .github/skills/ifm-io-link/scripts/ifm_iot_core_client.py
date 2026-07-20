#!/usr/bin/env python3
"""IFM IoT Core REST client with discovery, TLS and fail-closed writes."""

from __future__ import annotations

import argparse
import base64
import json
import os
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from common import EXIT_DEVICE, EXIT_SAFETY, EXIT_TRANSPORT, ToolError, emit, envelope, fail
from decode_process_data import (
    normalize_hex,
    parse_mode_values,
    select_process,
    select_profile,
)

SOURCE_URLS = [
    "https://github.com/ifm/iot-core",
    "https://www.ifm.com/cz/cs/product/AL1306",
]

SERVICE_SUFFIXES = {
    "getdatamulti": "/getdatamulti",
    "vendor_id": "/vendorid/getdata",
    "device_id": "/deviceid/getdata",
    "product_name": "/productname/getdata",
    "pdin_read": "/pdin/getdata",
    "pdout_read": "/pdout/getdata",
    "pdout_write": "/pdout/setdata",
    "isdu_read": "/iolreadacyclic",
    "isdu_write": "/iolwriteacyclic",
}


def _redact(value: Any, secrets: list[str]) -> Any:
    if isinstance(value, dict):
        return {
            key: ("<redacted>" if key.lower() in {"password", "passwd", "token", "authorization"} else _redact(item, secrets))
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [_redact(item, secrets) for item in value]
    if isinstance(value, str):
        result = value
        for secret in secrets:
            if secret:
                result = result.replace(secret, "<redacted>")
        return result
    return value


class IoTCoreClient:
    def __init__(
        self,
        base_url: str,
        timeout: float = 5.0,
        *,
        ca_file: Path | None = None,
        auth_mode: str = "none",
        code_format: str = "auto",
    ):
        parsed = urllib.parse.urlparse(base_url)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ToolError("base URL must be an absolute http:// or https:// URL")
        if parsed.username or parsed.password:
            raise ToolError("Do not embed credentials in the base URL")
        if auth_mode != "none" and parsed.scheme != "https":
            raise ToolError("Authentication requires an https:// endpoint", EXIT_SAFETY)
        if ca_file is not None and not ca_file.is_file():
            raise ToolError(f"CA file does not exist: {ca_file}")
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.auth_mode = auth_mode
        self.code_format = code_format
        self._negotiated_code: str | int | None = None
        self._ssl_context = ssl.create_default_context(cafile=str(ca_file) if ca_file else None)
        self._cid = int(time.time() * 1000) % 2_000_000_000
        self._username = os.environ.get("IFM_IOT_USERNAME")
        self._password = os.environ.get("IFM_IOT_PASSWORD")
        self._token = os.environ.get("IFM_IOT_TOKEN")
        self._secrets = [
            item for item in (self._username, self._password, self._token) if item
        ]
        self._validate_auth()

    def _validate_auth(self) -> None:
        missing = []
        if self.auth_mode in {"ifm-json", "basic"}:
            if not self._username:
                missing.append("IFM_IOT_USERNAME")
            if not self._password:
                missing.append("IFM_IOT_PASSWORD")
        elif self.auth_mode == "bearer" and not self._token:
            missing.append("IFM_IOT_TOKEN")
        if missing:
            raise ToolError(
                "Authentication environment is incomplete",
                EXIT_SAFETY,
                {"missing_environment_variables": missing},
            )

    def _next_cid(self) -> int:
        self._cid += 1
        return self._cid

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        if self.auth_mode == "basic":
            value = base64.b64encode(
                f"{self._username}:{self._password}".encode("utf-8")
            ).decode("ascii")
            headers["Authorization"] = f"Basic {value}"
        elif self.auth_mode == "bearer":
            headers["Authorization"] = f"Bearer {self._token}"
        return headers

    def _send(self, request: urllib.request.Request) -> Any:
        try:
            with urllib.request.urlopen(
                request, timeout=self.timeout, context=self._ssl_context
            ) as response:
                raw = response.read()
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")
            raise ToolError(
                f"HTTP {exc.code}: {exc.reason}",
                EXIT_TRANSPORT,
                {"response_body": _redact(detail[:1000], self._secrets)},
            ) from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise ToolError(
                f"Transport failure: {_redact(str(exc), self._secrets)}",
                EXIT_TRANSPORT,
            ) from exc
        try:
            return json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ToolError(
                "Device returned invalid JSON",
                EXIT_TRANSPORT,
                {
                    "response_body": _redact(
                        raw[:500].decode("utf-8", "replace"), self._secrets
                    )
                },
            ) from exc

    def _body(self, address: str, data: Any, code: str | int) -> dict[str, Any]:
        body: dict[str, Any] = {"code": code, "cid": self._next_cid(), "adr": address}
        if data is not None:
            body["data"] = data
        if self.auth_mode == "ifm-json":
            body["auth"] = {
                "user": base64.b64encode(self._username.encode("utf-8")).decode("ascii"),
                "passwd": base64.b64encode(self._password.encode("utf-8")).decode("ascii"),
            }
        return body

    def _call_once(self, address: str, data: Any, code: str | int) -> dict[str, Any]:
        request = urllib.request.Request(
            self.base_url,
            data=json.dumps(self._body(address, data, code)).encode("utf-8"),
            headers=self._headers(),
            method="POST",
        )
        response = self._send(request)
        if not isinstance(response, dict):
            raise ToolError("IoT Core response is not a JSON object", EXIT_DEVICE)
        response_code = response.get("code")
        if response_code not in (200, "200"):
            raise ToolError(
                f"IoT Core service failed with code {response_code!r}",
                EXIT_DEVICE,
                {"response": _redact(response, self._secrets)},
            )
        return response

    def _negotiate(self) -> str | int:
        if self.code_format == "string":
            self._negotiated_code = "request"
            return self._negotiated_code
        if self.code_format == "numeric":
            self._negotiated_code = 10
            return self._negotiated_code
        if self._negotiated_code is not None:
            return self._negotiated_code
        failures = []
        for code in ("request", 10):
            try:
                self._call_once("gettree", None, code)
                self._negotiated_code = code
                return code
            except ToolError as exc:
                failures.append({"format": code, "error": exc.message})
        raise ToolError(
            "Read-only gettree negotiation failed for both supported request codes",
            EXIT_DEVICE,
            {"attempts": failures},
        )

    def call(self, address: str, data: Any = None, *, mutation: bool = False) -> dict[str, Any]:
        code = self._negotiate()
        # A mutation is sent exactly once. Format fallback occurs only in _negotiate()
        # through read-only gettree requests.
        return self._call_once(address, data, code)

    def direct_get(self, address: str) -> Any:
        url = f"{self.base_url}/{address.lstrip('/')}"
        return self._send(
            urllib.request.Request(url, headers=self._headers(), method="GET")
        )


def device_path(port: int, suffix: str) -> str:
    return f"/iolinkmaster/port[{port}]/iolinkdevice/{suffix.lstrip('/')}"


def typical_services(port: int) -> dict[str, str]:
    return {
        "getdatamulti": "/getdatamulti",
        **{
            name: device_path(port, suffix)
            for name, suffix in SERVICE_SUFFIXES.items()
            if name != "getdatamulti"
        },
    }


def _tree_strings(value: Any, prefix: str = "") -> list[str]:
    result: list[str] = []
    if isinstance(value, str):
        if value.startswith("/") or "/" in value:
            result.append(value)
    elif isinstance(value, list):
        for item in value:
            result.extend(_tree_strings(item, prefix))
    elif isinstance(value, dict):
        direct = value.get("adr") or value.get("address")
        if isinstance(direct, str):
            result.append(direct)
        identifier = value.get("identifier")
        next_prefix = prefix
        if isinstance(identifier, str) and identifier:
            next_prefix = f"{prefix.rstrip('/')}/{identifier}" if prefix else identifier
            if "/" in next_prefix:
                result.append(next_prefix)
        for key, item in value.items():
            if key not in {"adr", "address", "identifier"}:
                result.extend(_tree_strings(item, next_prefix))
    return result


def discover_services(client: IoTCoreClient, port: int) -> dict[str, Any]:
    response = client.call("gettree")
    candidates = sorted(set(_tree_strings(response.get("data"))))
    typical = typical_services(port)
    services: dict[str, Any] = {}
    for logical, usual in typical.items():
        suffix = SERVICE_SUFFIXES[logical]
        matches = [
            value
            for value in candidates
            if value.rstrip("/").lower().endswith(suffix.lower())
        ]
        actual = matches[0] if len(matches) == 1 else None
        services[logical] = {
            "logical_service": logical,
            "typical_path": usual,
            "actual_path": actual,
            "discovered": actual is not None,
            "ambiguous_matches": matches if len(matches) > 1 else [],
        }
    return {"services": services, "tree": response}


def require_service(discovery: dict[str, Any], logical: str) -> str:
    item = discovery["services"][logical]
    if not item["discovered"]:
        raise ToolError(
            f"Live gettree did not uniquely confirm service {logical}",
            EXIT_SAFETY,
            item,
        )
    return item["actual_path"]


def unwrap_value(item: Any) -> Any:
    current = item
    for _ in range(5):
        if not isinstance(current, dict):
            return current
        if "value" in current:
            return current["value"]
        if "data" in current:
            current = current["data"]
            continue
        return current
    return current


def multi_values(response: dict[str, Any], paths: list[str]) -> dict[str, Any]:
    data = response.get("data")
    if not isinstance(data, dict):
        raise ToolError("getdatamulti returned no address map", EXIT_DEVICE)
    result: dict[str, Any] = {}
    for path in paths:
        item = data.get(path)
        if item is None:
            raise ToolError(
                f"Identity response is missing {path}",
                EXIT_DEVICE,
                {"available": sorted(data)},
            )
        if isinstance(item, dict) and item.get("code") not in (None, 200, "200"):
            raise ToolError(f"Identity read failed for {path}", EXIT_DEVICE, {"item": item})
        result[path] = unwrap_value(item)
    return result


def numeric_identity(value: Any) -> int:
    if isinstance(value, bool):
        raise ToolError("Boolean value cannot be a device identity", EXIT_DEVICE)
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        text = value.strip()
        if text.lower().startswith("0x"):
            return int(text, 16)
        if all(char in "0123456789abcdefABCDEF" for char in text):
            if any(char in "abcdefABCDEF" for char in text) or (
                len(text) in {4, 6} and text.startswith("0")
            ):
                return int(text, 16)
            return int(text, 10)
    raise ToolError(f"Cannot parse numeric device identity: {value!r}", EXIT_DEVICE)


def product_identity(value: Any) -> str:
    if not isinstance(value, str):
        return str(value)
    text = value.strip()
    if len(text) % 2 == 0 and text and all(char in "0123456789abcdefABCDEF" for char in text):
        try:
            decoded = bytes.fromhex(text).decode("utf-8").strip("\x00 ")
            if decoded:
                return decoded
        except (ValueError, UnicodeDecodeError):
            pass
    return text


def read_identity(
    client: IoTCoreClient, port: int, discovery: dict[str, Any] | None = None
) -> dict[str, Any]:
    if discovery:
        paths = [
            require_service(discovery, "vendor_id"),
            require_service(discovery, "device_id"),
            require_service(discovery, "product_name"),
        ]
        multi_path = require_service(discovery, "getdatamulti")
    else:
        paths = [
            device_path(port, "vendorid/getdata"),
            device_path(port, "deviceid/getdata"),
            device_path(port, "productname/getdata"),
        ]
        multi_path = "/getdatamulti"
    values = multi_values(client.call(multi_path, {"datatosend": paths}), paths)
    return {
        "vendor_id": numeric_identity(values[paths[0]]),
        "device_id": numeric_identity(values[paths[1]]),
        "product_id": product_identity(values[paths[2]]),
    }


def load_selected_profile(path: Path, selector: str) -> dict[str, Any]:
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ToolError(f"Cannot read profile: {exc}") from exc
    return select_profile(document, selector)


def _profile_identity_gate(profile: dict[str, Any], args: argparse.Namespace) -> None:
    identity = profile.get("identity", {})
    expected = {
        "vendor_id": args.expected_vendor_id,
        "device_id": args.expected_device_id,
        "product_id": args.expected_product,
    }
    profiled = {
        "vendor_id": identity.get("vendor_id"),
        "device_id": identity.get("device_id"),
        "product_id": identity.get("product_id"),
    }
    if expected != profiled:
        raise ToolError(
            "Expected identity must exactly match the selected profile",
            EXIT_SAFETY,
            {"expected": expected, "profile": profiled},
        )


def mutation_gate(
    args: argparse.Namespace,
    client: IoTCoreClient,
    profile: dict[str, Any],
    discovery: dict[str, Any],
) -> dict[str, Any]:
    required = {
        "--expected-vendor-id": args.expected_vendor_id,
        "--expected-device-id": args.expected_device_id,
        "--expected-product": args.expected_product,
        "--confirm-product": args.confirm_product,
        "--backup-file": args.backup_file,
        "--confirm-maintenance-window": args.confirm_maintenance_window,
        "--confirm-no-fieldbus-owner": args.confirm_no_fieldbus_owner,
    }
    missing = [name for name, value in required.items() if value in (None, "", False)]
    if missing:
        raise ToolError("Mutation gate is incomplete", EXIT_SAFETY, {"missing": missing})
    if args.confirm_product != args.expected_product:
        raise ToolError("--confirm-product must exactly match --expected-product", EXIT_SAFETY)
    _profile_identity_gate(profile, args)
    identity = read_identity(client, args.port, discovery)
    expected = {
        "vendor_id": args.expected_vendor_id,
        "device_id": args.expected_device_id,
        "product_id": args.expected_product,
    }
    if identity != expected:
        raise ToolError(
            "Connected identity does not match the approved target",
            EXIT_SAFETY,
            {"expected": expected, "actual": identity},
        )
    return identity


def save_backup(
    path: Path,
    *,
    identity: dict[str, Any],
    operation: str,
    before: Any,
    intended_request: Any,
    rollback: str,
    readable_original_state: bool = True,
) -> None:
    payload = {
        "created_at": datetime.now(timezone.utc).isoformat(),
        "identity": identity,
        "operation": operation,
        "readable_original_state": readable_original_state,
        "before": before,
        "after": None,
        "verified": False,
        "intended_request": intended_request,
        "rollback": rollback,
    }
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("x", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
    except FileExistsError as exc:
        raise ToolError(
            f"Backup file already exists; refusing to overwrite it: {path}", EXIT_SAFETY
        ) from exc


def finish_backup(path: Path, *, after: Any, verified: bool) -> None:
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["after"] = after
    payload["verified"] = verified
    payload["finished_at"] = datetime.now(timezone.utc).isoformat()
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def find_variable(profile: dict[str, Any], index: int, subindex: int) -> dict[str, Any]:
    for variable in profile.get("variables", []):
        if variable.get("index") == index and variable.get("subindex", 0) == subindex:
            return variable
        if variable.get("index") == index:
            for member in variable.get("members", []):
                if member.get("subindex") == subindex:
                    return {**member, "index": index}
    raise ToolError(
        "ISDU index/subindex is not declared by the selected profile",
        diagnostics={"index": index, "subindex": subindex},
    )


def validate_encoded_value(value: str, definition: dict[str, Any]) -> str:
    normalized = normalize_hex(value)
    bits = definition.get("bit_length")
    if isinstance(bits, int) and len(normalized) // 2 != (bits + 7) // 8:
        raise ToolError(
            "Encoded value length does not match the profile",
            diagnostics={
                "declared_bits": bits,
                "expected_encoded_bytes": (bits + 7) // 8,
                "actual_encoded_bytes": len(normalized) // 2,
            },
        )
    datatype = str(definition.get("type", ""))
    if datatype in {"Integer", "IntegerT", "UInteger", "UIntegerT", "Boolean", "BooleanT"}:
        unsigned = int(normalized, 16)
        if datatype in {"Integer", "IntegerT"} and isinstance(bits, int):
            sign_bit = 1 << (bits - 1)
            numeric = unsigned - (1 << bits) if unsigned & sign_bit else unsigned
        else:
            numeric = unsigned
        if datatype in {"Boolean", "BooleanT"} and numeric not in {0, 1}:
            raise ToolError("Boolean ISDU value must be encoded as 00 or 01")
        enumerations = definition.get("enumerations") or {}
        if enumerations and str(numeric) not in enumerations:
            raise ToolError(
                "Encoded value is not declared by the profile enumeration",
                diagnostics={"value": numeric, "allowed": sorted(enumerations)},
            )
        valid_ranges = definition.get("valid_ranges") or []
        if valid_ranges and not any(
            item.get("lower") <= numeric <= item.get("upper")
            for item in valid_ranges
            if isinstance(item.get("lower"), (int, float))
            and isinstance(item.get("upper"), (int, float))
        ):
            raise ToolError(
                "Encoded value is outside all profile ranges",
                diagnostics={"value": numeric, "valid_ranges": valid_ranges},
            )
    return normalized


def validate_isdu_write(
    profile: dict[str, Any], index: int, subindex: int, value: str
) -> tuple[dict[str, Any], str]:
    if index == 2:
        raise ToolError("Index 2 is write-only System Command; use system-command", EXIT_SAFETY)
    variable = find_variable(profile, index, subindex)
    access = str(variable.get("access", "")).lower()
    if access in {"ro", "r", "read", "readonly"}:
        raise ToolError("Profile marks the ISDU item read-only", EXIT_SAFETY)
    if access in {"wo", "w", "write", "writeonly"}:
        raise ToolError(
            "Generic isdu-write refuses write-only items because readback is impossible",
            EXIT_SAFETY,
        )
    if access not in {"rw", "wr", "readwrite"}:
        raise ToolError("Profile does not prove read/write access for the ISDU item", EXIT_SAFETY)
    return variable, validate_encoded_value(value, variable)


def normalize_response_hex(response: Any) -> str:
    value = unwrap_value(response)
    if not isinstance(value, str):
        raise ToolError("Readback contains no hexadecimal value", EXIT_DEVICE)
    try:
        return normalize_hex(value)
    except ToolError as exc:
        raise ToolError("Readback is not valid hexadecimal data", EXIT_DEVICE) from exc


def verify_live_process_condition(
    client: IoTCoreClient,
    read_path: str,
    profile: dict[str, Any],
    process: dict[str, Any],
) -> dict[str, Any] | None:
    condition = process.get("condition")
    if not condition:
        return None
    index = condition.get("index")
    subindex = condition.get("subindex", 0)
    expected = condition.get("equals")
    if not isinstance(index, int):
        raise ToolError(
            "Conditional process map does not resolve its selector index", EXIT_SAFETY
        )
    variable = find_variable(profile, index, subindex)
    raw_hex = normalize_response_hex(
        client.call(read_path, {"index": index, "subindex": subindex})
    )
    unsigned = int(raw_hex, 16)
    bits = variable.get("bit_length")
    if variable.get("type") in {"Integer", "IntegerT"} and isinstance(bits, int):
        sign_bit = 1 << (bits - 1)
        actual = unsigned - (1 << bits) if unsigned & sign_bit else unsigned
    else:
        actual = unsigned
    if actual != expected:
        raise ToolError(
            "Live process-map selector does not match the approved output map",
            EXIT_SAFETY,
            {
                "process_id": process.get("id"),
                "variable_id": condition.get("variable_id"),
                "index": index,
                "subindex": subindex,
                "expected": expected,
                "actual": actual,
            },
        )
    return {
        "process_id": process.get("id"),
        "variable_id": condition.get("variable_id"),
        "index": index,
        "subindex": subindex,
        "value": actual,
        "raw_hex": raw_hex,
    }


def add_mutation_arguments(subparser: argparse.ArgumentParser) -> None:
    subparser.add_argument("--profile", type=Path, required=True)
    subparser.add_argument("--selector", required=True)
    subparser.add_argument("--apply", action="store_true", help="Execute the write")
    subparser.add_argument("--expected-vendor-id", type=int)
    subparser.add_argument("--expected-device-id", type=int)
    subparser.add_argument("--expected-product")
    subparser.add_argument("--confirm-product")
    subparser.add_argument("--backup-file", type=Path)
    subparser.add_argument("--confirm-maintenance-window", action="store_true")
    subparser.add_argument("--confirm-no-fieldbus-owner", action="store_true")


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser(description=__doc__)
    result.add_argument("--base-url", required=True, help="Master endpoint, optionally /addbatch")
    result.add_argument("--timeout", type=float, default=5.0)
    result.add_argument("--port", type=int, default=1)
    result.add_argument("--ca-file", type=Path)
    result.add_argument(
        "--auth-mode", choices=("none", "ifm-json", "basic", "bearer"), default="none"
    )
    result.add_argument(
        "--code-format", choices=("auto", "string", "numeric"), default="auto"
    )
    commands = result.add_subparsers(dest="command", required=True)

    commands.add_parser("identity")
    commands.add_parser("tree")
    commands.add_parser("discover")
    query = commands.add_parser("querytree")
    query.add_argument("--data", default="{}", help="JSON service data")
    commands.add_parser("pdin")
    direct = commands.add_parser("get")
    direct.add_argument("address")
    call = commands.add_parser("call")
    call.add_argument("address")
    call.add_argument("--data", help="JSON service data")
    isdu_read = commands.add_parser("isdu-read")
    isdu_read.add_argument("index", type=int)
    isdu_read.add_argument("--subindex", type=int, default=0)

    pdout = commands.add_parser("pdout-write")
    pdout.add_argument("value", help="Exact full PDOut hexadecimal value")
    pdout.add_argument("--process-id")
    pdout.add_argument("--mode-value", action="append", default=[])
    add_mutation_arguments(pdout)

    isdu_write = commands.add_parser("isdu-write")
    isdu_write.add_argument("index", type=int)
    isdu_write.add_argument("value", help="IODD-encoded hexadecimal value")
    isdu_write.add_argument("--subindex", type=int, default=0)
    add_mutation_arguments(isdu_write)

    command = commands.add_parser("system-command")
    command.add_argument("value", type=int)
    command.add_argument("--confirm-system-command", type=int)
    command.add_argument("--confirm-persistent-or-destructive", action="store_true")
    add_mutation_arguments(command)
    return result


def parse_json_argument(value: str | None) -> Any:
    if value is None:
        return None
    try:
        return json.loads(value)
    except json.JSONDecodeError as exc:
        raise ToolError(f"Invalid JSON in --data: {exc}") from exc


def validate_port(port: int) -> None:
    if port < 1 or port > 64:
        raise ToolError("Port must be between 1 and 64")


def dry_run(
    args: argparse.Namespace, request: dict[str, Any], profile: dict[str, Any]
) -> int:
    emit(
        envelope(
            ok=True,
            operation=args.command,
            target={"base_url": args.base_url, "port": args.port},
            identity=profile.get("identity"),
            data={
                "dry_run": True,
                "request": request,
                "required_to_apply": [
                    "--apply",
                    "--expected-vendor-id",
                    "--expected-device-id",
                    "--expected-product",
                    "--confirm-product",
                    "--backup-file",
                    "--confirm-maintenance-window",
                    "--confirm-no-fieldbus-owner",
                ],
            },
            diagnostics=["Static validation passed. No network write was sent."],
            sources=profile.get("sources") or SOURCE_URLS,
        )
    )
    return 0


def _system_command(profile: dict[str, Any], value: int) -> dict[str, Any]:
    for item in profile.get("system_commands", []):
        if item.get("value") == value:
            return item
    raise ToolError(
        "System Command is not declared by the selected profile", EXIT_SAFETY
    )


def _read_related_parameters(
    client: IoTCoreClient,
    path: str,
    profile: dict[str, Any],
    command: dict[str, Any],
) -> list[dict[str, Any]]:
    result = []
    for related in command.get("backup_parameters", []):
        index = related.get("index")
        subindex = related.get("subindex", 0)
        find_variable(profile, index, subindex)
        response = client.call(path, {"index": index, "subindex": subindex})
        result.append({"index": index, "subindex": subindex, "response": response})
    return result


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    operation = args.command
    target = {"base_url": args.base_url, "port": args.port}
    try:
        validate_port(args.port)
        client = IoTCoreClient(
            args.base_url,
            args.timeout,
            ca_file=args.ca_file,
            auth_mode=args.auth_mode,
            code_format=args.code_format,
        )
        identity: Any = None

        if operation == "identity":
            identity = read_identity(client, args.port)
            data: Any = identity
        elif operation == "tree":
            data = client.call("gettree")
        elif operation == "discover":
            data = discover_services(client, args.port)
        elif operation == "querytree":
            data = client.call("/querytree", parse_json_argument(args.data))
        elif operation == "pdin":
            data = client.call(device_path(args.port, "pdin/getdata"))
        elif operation == "get":
            data = client.direct_get(args.address)
        elif operation == "call":
            data = client.call(args.address, parse_json_argument(args.data))
        elif operation == "isdu-read":
            data = client.call(
                device_path(args.port, "iolreadacyclic"),
                {"index": args.index, "subindex": args.subindex},
            )
        elif operation in {"pdout-write", "isdu-write", "system-command"}:
            profile = load_selected_profile(args.profile, args.selector)
            if operation == "pdout-write":
                process = select_process(
                    profile,
                    "out",
                    args.process_id,
                    parse_mode_values(args.mode_value),
                )
                normalized = normalize_hex(args.value)
                if len(normalized) * 4 != process.get("bit_length"):
                    raise ToolError(
                        "PDOut value length does not match selected process map",
                        diagnostics={
                            "process_id": process.get("id"),
                            "expected_bits": process.get("bit_length"),
                            "actual_bits": len(normalized) * 4,
                        },
                    )
                request_data = {"newvalue": normalized}
                logical_write, logical_read = "pdout_write", "pdout_read"
                read_request = None
                rollback = "Write the exact normalized pre-read PDOut value."
            elif operation == "isdu-write":
                _, normalized = validate_isdu_write(
                    profile, args.index, args.subindex, args.value
                )
                request_data = {
                    "index": args.index,
                    "subindex": args.subindex,
                    "value": normalized,
                }
                logical_write, logical_read = "isdu_write", "isdu_read"
                read_request = {"index": args.index, "subindex": args.subindex}
                rollback = (
                    f"Write the backed-up value to ISDU index {args.index}, "
                    f"subindex {args.subindex} after revalidating identity and ownership."
                )
            else:
                command = _system_command(profile, args.value)
                if args.confirm_system_command != args.value:
                    raise ToolError(
                        "--confirm-system-command must exactly match the command value",
                        EXIT_SAFETY,
                    )
                if (
                    command.get("risk_class")
                    in {"persistent", "destructive", "persistent_or_destructive"}
                    and not args.confirm_persistent_or_destructive
                ):
                    raise ToolError(
                        "Persistent/destructive command requires "
                        "--confirm-persistent-or-destructive",
                        EXIT_SAFETY,
                    )
                normalized = f"{args.value:02X}"
                request_data = {"index": 2, "subindex": 0, "value": normalized}
                logical_write, logical_read = "isdu_write", "isdu_read"
                read_request = None
                rollback = command.get(
                    "rollback",
                    "Follow the device-specific recovery procedure; a System "
                    "Command has no readable original value.",
                )

            typical_write = typical_services(args.port)[logical_write]
            if not args.apply:
                return dry_run(
                    args, {"adr": typical_write, "data": request_data}, profile
                )

            discovery = discover_services(client, args.port)
            write_path = require_service(discovery, logical_write)
            read_path = require_service(discovery, logical_read)
            identity = mutation_gate(args, client, profile, discovery)
            process_condition = None
            if operation == "pdout-write":
                process_condition = verify_live_process_condition(
                    client,
                    require_service(discovery, "isdu_read"),
                    profile,
                    process,
                )

            if operation == "system-command":
                before = {
                    "command_original_state": None,
                    "reason": "ISDU index 2 is write-only and was not pre-read.",
                    "related_parameters": _read_related_parameters(
                        client, read_path, profile, command
                    ),
                }
                readable = False
            else:
                before = client.call(read_path, read_request)
                readable = True
            save_backup(
                args.backup_file,
                identity=identity,
                operation=operation,
                before=before,
                intended_request={"adr": write_path, "data": request_data},
                rollback=rollback,
                readable_original_state=readable,
            )
            write_response = client.call(write_path, request_data, mutation=True)

            if operation == "system-command":
                after = {
                    "write_response": write_response,
                    "readback": None,
                    "reason": "Write-only System Command cannot be read back.",
                    "verification_status": "acknowledged_without_readback",
                }
                finish_backup(args.backup_file, after=after, verified=False)
                data = {
                    "write": write_response,
                    "readback": None,
                    "verification_status": "acknowledged_without_readback",
                    "backup_file": str(args.backup_file),
                    "discovery": discovery["services"],
                }
            else:
                readback = client.call(read_path, read_request)
                expected_hex = normalized
                actual_hex = normalize_response_hex(readback)
                verified = actual_hex == expected_hex
                finish_backup(args.backup_file, after=readback, verified=verified)
                if not verified:
                    raise ToolError(
                        "Write readback does not match the requested value",
                        EXIT_DEVICE,
                        {
                            "expected_hex": expected_hex,
                            "actual_hex": actual_hex,
                            "rollback": rollback,
                            "backup_file": str(args.backup_file),
                        },
                    )
                data = {
                    "write": write_response,
                    "readback": readback,
                    "verified_hex": actual_hex,
                    "backup_file": str(args.backup_file),
                    "discovery": discovery["services"],
                    "process_condition": process_condition,
                }
        else:
            raise ToolError(f"Unsupported operation: {operation}")

        emit(
            envelope(
                ok=True,
                operation=operation,
                target=target,
                identity=identity,
                data=data,
                sources=SOURCE_URLS,
            )
        )
        return 0
    except ToolError as exc:
        return fail(operation, exc, target=target)


if __name__ == "__main__":
    sys.exit(main())
