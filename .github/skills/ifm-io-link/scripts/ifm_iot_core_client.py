#!/usr/bin/env python3
"""Safe IFM IoT Core REST client with read-first and guarded write workflows."""

from __future__ import annotations

import argparse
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

from common import (
    EXIT_DEVICE,
    EXIT_SAFETY,
    EXIT_TRANSPORT,
    ToolError,
    emit,
    envelope,
    fail,
)

SOURCE_URLS = [
    "https://github.com/ifm/iot-core",
    "https://www.ifm.com/na/en/shared/io-link/system/io-link-for-iiot",
]


class IoTCoreClient:
    def __init__(self, base_url: str, timeout: float = 5.0):
        parsed = urllib.parse.urlparse(base_url)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ToolError("base URL must be an absolute http:// or https:// URL")
        if parsed.username or parsed.password:
            raise ToolError("Do not embed credentials in the base URL")
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self._ssl_context = ssl.create_default_context()
        self._cid = int(time.time() * 1000) % 2_000_000_000

    def _next_cid(self) -> int:
        self._cid += 1
        return self._cid

    def _send(self, request: urllib.request.Request) -> Any:
        try:
            with urllib.request.urlopen(
                request,
                timeout=self.timeout,
                context=self._ssl_context,
            ) as response:
                raw = response.read()
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")
            raise ToolError(
                f"HTTP {exc.code}: {exc.reason}",
                EXIT_TRANSPORT,
                {"response_body": detail[:1000]},
            ) from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise ToolError(f"Transport failure: {exc}", EXIT_TRANSPORT) from exc
        try:
            return json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ToolError(
                "Device returned invalid JSON",
                EXIT_TRANSPORT,
                {"response_body": raw[:500].decode("utf-8", "replace")},
            ) from exc

    def call(self, address: str, data: Any = None) -> dict[str, Any]:
        body: dict[str, Any] = {
            "code": "request",
            "cid": self._next_cid(),
            "adr": address,
        }
        if data is not None:
            body["data"] = data
        request = urllib.request.Request(
            self.base_url,
            data=json.dumps(body).encode("utf-8"),
            headers={"Content-Type": "application/json", "Accept": "application/json"},
            method="POST",
        )
        response = self._send(request)
        if not isinstance(response, dict):
            raise ToolError("IoT Core response is not a JSON object", EXIT_DEVICE)
        code = response.get("code")
        if code not in (200, "200"):
            raise ToolError(
                f"IoT Core service failed with code {code!r}",
                EXIT_DEVICE,
                {"response": response},
            )
        return response

    def direct_get(self, address: str) -> Any:
        url = f"{self.base_url}/{address.lstrip('/')}"
        return self._send(
            urllib.request.Request(
                url,
                headers={"Accept": "application/json"},
                method="GET",
            )
        )


def device_path(port: int, suffix: str) -> str:
    return f"/iolinkmaster/port[{port}]/iolinkdevice/{suffix.lstrip('/')}"


def unwrap_value(item: Any) -> Any:
    current = item
    for _ in range(4):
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
            raise ToolError(
                f"Identity read failed for {path}",
                EXIT_DEVICE,
                {"item": item},
            )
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
            decoded = bytes.fromhex(text).decode("utf-8").strip("\\x00 ")
            if decoded:
                return decoded
        except (ValueError, UnicodeDecodeError):
            pass
    return text


def read_identity(client: IoTCoreClient, port: int) -> dict[str, Any]:
    paths = [
        device_path(port, "vendorid/getdata"),
        device_path(port, "deviceid/getdata"),
        device_path(port, "productname/getdata"),
    ]
    response = client.call("/getdatamulti", {"datatosend": paths})
    values = multi_values(response, paths)
    return {
        "vendor_id": numeric_identity(values[paths[0]]),
        "device_id": numeric_identity(values[paths[1]]),
        "product_id": product_identity(values[paths[2]]),
    }


def mutation_gate(args: argparse.Namespace, client: IoTCoreClient) -> dict[str, Any]:
    required = {
        "--expected-vendor-id": args.expected_vendor_id,
        "--expected-device-id": args.expected_device_id,
        "--expected-product": args.expected_product,
        "--confirm-product": args.confirm_product,
        "--backup-file": args.backup_file,
    }
    missing = [name for name, value in required.items() if value in (None, "")]
    if missing:
        raise ToolError(
            "Mutation gate is incomplete",
            EXIT_SAFETY,
            {"missing": missing},
        )
    if args.confirm_product != args.expected_product:
        raise ToolError(
            "--confirm-product must exactly match --expected-product",
            EXIT_SAFETY,
        )
    identity = read_identity(client, args.port)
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
) -> None:
    payload = {
        "created_at": datetime.now(timezone.utc).isoformat(),
        "identity": identity,
        "operation": operation,
        "before": before,
        "intended_request": intended_request,
        "rollback": "Reapply the exact pre-read value only after validating ownership and identity.",
    }
    try:
        with path.open("x", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
    except FileExistsError as exc:
        raise ToolError(
            f"Backup file already exists; refusing to overwrite it: {path}",
            EXIT_SAFETY,
        ) from exc


def add_mutation_arguments(subparser: argparse.ArgumentParser) -> None:
    subparser.add_argument("--apply", action="store_true", help="Execute the write")
    subparser.add_argument("--expected-vendor-id", type=int)
    subparser.add_argument("--expected-device-id", type=int)
    subparser.add_argument("--expected-product")
    subparser.add_argument("--confirm-product")
    subparser.add_argument("--backup-file", type=Path)


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser(description=__doc__)
    result.add_argument("--base-url", required=True, help="Master endpoint, optionally including /addbatch")
    result.add_argument("--timeout", type=float, default=5.0)
    result.add_argument("--port", type=int, default=1)
    commands = result.add_subparsers(dest="command", required=True)

    commands.add_parser("identity")
    commands.add_parser("tree")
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
    add_mutation_arguments(pdout)
    isdu_write = commands.add_parser("isdu-write")
    isdu_write.add_argument("index", type=int)
    isdu_write.add_argument("value", help="IODD-encoded hexadecimal value")
    isdu_write.add_argument("--subindex", type=int, default=0)
    add_mutation_arguments(isdu_write)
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


def dry_run(args: argparse.Namespace, request: dict[str, Any]) -> int:
    emit(
        envelope(
            ok=True,
            operation=args.command,
            target={"base_url": args.base_url, "port": args.port},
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
                ],
            },
            diagnostics=["No network write was sent."],
            sources=SOURCE_URLS,
        )
    )
    return 0


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    operation = args.command
    target = {"base_url": args.base_url, "port": args.port}
    try:
        validate_port(args.port)
        client = IoTCoreClient(args.base_url, args.timeout)
        identity: Any = None

        if operation == "identity":
            identity = read_identity(client, args.port)
            data: Any = identity
        elif operation == "tree":
            data = client.call("gettree")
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
        elif operation == "pdout-write":
            request_data = {"newvalue": args.value.upper()}
            address = device_path(args.port, "pdout/setdata")
            if not args.apply:
                return dry_run(args, {"adr": address, "data": request_data})
            identity = mutation_gate(args, client)
            before = client.call(device_path(args.port, "pdout/getdata"))
            save_backup(
                args.backup_file,
                identity=identity,
                operation=operation,
                before=before,
                intended_request={"adr": address, "data": request_data},
            )
            data = client.call(address, request_data)
        elif operation == "isdu-write":
            request_data = {
                "index": args.index,
                "subindex": args.subindex,
                "value": args.value.upper(),
            }
            address = device_path(args.port, "iolwriteacyclic")
            if not args.apply:
                return dry_run(args, {"adr": address, "data": request_data})
            identity = mutation_gate(args, client)
            before = client.call(
                device_path(args.port, "iolreadacyclic"),
                {"index": args.index, "subindex": args.subindex},
            )
            save_backup(
                args.backup_file,
                identity=identity,
                operation=operation,
                before=before,
                intended_request={"adr": address, "data": request_data},
            )
            data = client.call(address, request_data)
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
