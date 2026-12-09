#!/usr/bin/env python3
"""IFM IoT Core REST client with discovery, TLS and fail-closed writes."""

from __future__ import annotations

import argparse
import base64
import json
import os
import re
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
from ifm_connector.verified_https import build_device_opener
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

READ_SERVICES = {"getidentity", "gettree", "querytree", "getdata", "getdatamulti",
                 "getsubscriberlist", "getsubscriptioninfo", "iolreadacyclic"}
MUTATION_SERVICES = {
    "setdata": "setdata", "iolwriteacyclic": "isdu-write",
    "subscribe": "subscription", "unsubscribe": "subscription",
    "createsubscription": "subscription", "deletesubscription": "subscription",
    "settree": "master-config", "reboot": "master-config", "reset": "master-config",
}
_GUARDED_MUTATION = object()
_MASTER_TAG_MUTATION = object()


def canonical_address(address: str) -> str:
    # Normalize before classifying: GET query strings, percent encoding and dot
    # segments must never disguise a mutating service as a read.
    if not isinstance(address, str) or not address or any(c in address for c in "?#\\"):
        raise ToolError("Service address must be a plain local IoT Core path", EXIT_SAFETY)
    decoded = urllib.parse.unquote(address)
    if decoded != address or ":" in address or any(part in {".", ".."} for part in address.split("/")):
        raise ToolError("Encoded, external or relative service addresses are not allowed", EXIT_SAFETY)
    return "/" + address.strip("/")


def classify_service(address: str) -> str:
    path = canonical_address(address).lower()
    leaf = path.rsplit("/", 1)[-1]
    if leaf in READ_SERVICES:
        return "read"
    if leaf == "setdata" and path.endswith("/pdout/setdata"):
        return "pdout-write"
    return MUTATION_SERVICES.get(leaf, "unknown")


def require_read_service(address: str) -> None:
    classification = classify_service(address)
    if classification != "read":
        raise ToolError(
            "Service is not approved as read-only; use the operation-specific guarded command "
            "for mutations, or add an evidence-backed service classification",
            EXIT_SAFETY, {"address": address, "classification": classification},
        )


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
        auth_env: dict[str, str] | None = None,
        tls_leaf_sha256: str | None = None,
        connect_address: str | None = None,
        source_ip: str | None = None,
        interface_index: int | None = None,
    ):
        parsed = urllib.parse.urlparse(base_url)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ToolError("base URL must be an absolute http:// or https:// URL")
        if parsed.username or parsed.password or parsed.query or parsed.fragment:
            raise ToolError("Do not embed credentials in the base URL")
        if auth_mode != "none" and parsed.scheme != "https":
            raise ToolError("Authentication requires an https:// endpoint", EXIT_SAFETY)
        if ca_file is not None and not ca_file.is_file():
            raise ToolError(f"CA file does not exist: {ca_file}")
        if parsed.scheme != "https" and any(v is not None for v in (
            tls_leaf_sha256, connect_address, source_ip, interface_index,
        )):
            raise ToolError("Explicit local TLS routing settings require HTTPS", EXIT_SAFETY)
        self.base_url = base_url.rstrip("/")
        self.origin = f"{parsed.scheme}://{parsed.netloc}"
        self.timeout = timeout
        self.auth_mode = auth_mode
        self.code_format = code_format
        self._negotiated_code: str | int | None = None
        self._readable_resources: set[str] | None = None
        self._opener, self._ssl_context = build_device_opener(
            ca_file=ca_file, tls_leaf_sha256=tls_leaf_sha256, connect_address=connect_address,
            source_ip=source_ip, interface_index=interface_index,
        )
        self._cid = int(time.time() * 1000) % 2_000_000_000
        defaults = {"username": "IFM_IOT_USERNAME", "password": "IFM_IOT_PASSWORD", "token": "IFM_IOT_TOKEN"}
        self._auth_env = defaults if auth_env is None else auth_env
        if not isinstance(self._auth_env, dict) or any(
            k not in defaults or not isinstance(v, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z_0-9]*", v)
            for k, v in self._auth_env.items()
        ):
            raise ToolError("auth_env must map credential roles to environment variable names", EXIT_SAFETY)
        self._username = os.environ.get(self._auth_env.get("username", ""))
        self._password = os.environ.get(self._auth_env.get("password", ""))
        self._token = os.environ.get(self._auth_env.get("token", ""))
        credentials = [item for item in (self._username, self._password, self._token) if item]
        self._secrets = credentials + [base64.b64encode(item.encode()).decode("ascii") for item in credentials]
        if self._username and self._password:
            self._secrets.append(base64.b64encode(f"{self._username}:{self._password}".encode()).decode("ascii"))
        self._validate_auth()

    def _validate_auth(self) -> None:
        missing = []
        if self.auth_mode in {"ifm-json", "basic"}:
            if not self._username:
                missing.append(self._auth_env.get("username", "auth_env.username"))
            if not self._password:
                missing.append(self._auth_env.get("password", "auth_env.password"))
        elif self.auth_mode == "bearer" and not self._token:
            missing.append(self._auth_env.get("token", "auth_env.token"))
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
            with self._opener.open(request, timeout=self.timeout) as response:
                raw = response.read()
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")
            raise ToolError(
                f"HTTP {exc.code}: {exc.reason}",
                EXIT_TRANSPORT,
                {"http_status": exc.code, "response_body": _redact(detail[:1000], self._secrets)},
            ) from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            reason = getattr(exc, "reason", exc)
            raise ToolError(
                f"Transport failure: {_redact(str(exc), self._secrets)}",
                EXIT_TRANSPORT,
                {"stage": "tls_verification" if isinstance(reason, ssl.SSLCertVerificationError) else "transport"},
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

    def _check_reply(self, response: Any, *, mutation: bool = False) -> dict[str, Any]:
        if not isinstance(response, dict):
            raise ToolError("IoT Core response is not a JSON object", EXIT_DEVICE)
        response_code = response.get("code")
        allowed = {200, "200", 230, "230", 232, "232"} if mutation else {200, "200"}
        if not isinstance(response_code, (str, int)) or response_code not in allowed:
            details = {"iot_code": response_code, "response": _redact(response, self._secrets)}
            if response_code in (902, "902"):
                details["password_change_required"] = True
            raise ToolError(f"IoT Core service failed with code {response_code!r}", EXIT_DEVICE, details)
        return response

    def _call_once(self, address: str, data: Any, code: str | int) -> dict[str, Any]:
        if re.match(r"^/ifm-AL1590-\d+/", address):
            address = address[1:]
        request = urllib.request.Request(
            self.base_url,
            data=json.dumps(self._body(address, data, code)).encode("utf-8"),
            headers=self._headers(),
            method="POST",
        )
        mutation = classify_service(address) in {"setdata", "pdout-write", "isdu-write"}
        return self._check_reply(self._send(request), mutation=mutation)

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
        for address in ("gettree", "/getidentity"):
            for code in ("request", 10):
                try:
                    self._call_once(address, None, code)
                    self._negotiated_code = code
                    return code
                except ToolError as exc:
                    failures.append({"address": address, "format": code, "error": exc.message})
        raise ToolError(
            "Read-only gettree/getidentity negotiation failed for both supported request codes",
            EXIT_DEVICE,
            {"attempts": failures},
        )

    def call(self, address: str, data: Any = None, *, mutation: bool = False,
             _authorization: Any = None) -> dict[str, Any]:
        classification = classify_service(address)
        if classification != "read":
            guarded_io = _authorization is _GUARDED_MUTATION and classification in {"pdout-write", "isdu-write"}
            guarded_tag = (_authorization is _MASTER_TAG_MUTATION and classification == "setdata" and
                           re.fullmatch(r"/(?:ifm-AL1590-\d+/)?devicetag/applicationtag/setdata",
                                        canonical_address(address)))
            if not (mutation and (guarded_io or guarded_tag)):
                require_read_service(address)
        elif mutation:
            raise ToolError("Read service cannot be declared a mutation", EXIT_SAFETY)
        if canonical_address(address).lower().endswith("/getdatamulti"):
            paths = data.get("datatosend") if isinstance(data, dict) else None
            if not isinstance(paths, list) or not paths:
                raise ToolError("getdatamulti requires a nonempty datatosend address list")
            for path in paths:
                kind = classify_service(path)
                if kind == "read":
                    continue
                if kind != "unknown":
                    require_read_service(path)
                # getdatamulti takes data-resource addresses on AL1304, not
                # getdata service addresses. Prove each resource has a getdata
                # child in the live tree; never append arbitrary service names.
                if self._readable_resources is None:
                    self.call("gettree")
                if canonical_address(path) not in (self._readable_resources or set()):
                    raise ToolError("Batch resource has no discovered getdata service", EXIT_SAFETY,
                                    {"address": path})
        code = self._negotiate()
        # A mutation is sent exactly once. Format fallback occurs only in _negotiate()
        # through read-only gettree/getidentity requests.
        try:
            response = self._call_once(address, data, code)
        except ToolError as exc:
            if address != "gettree" or (exc.diagnostics or {}).get("iot_code") not in (404, "404"):
                raise
            response = self._call_once("/gettree", data, code)
        if canonical_address(address).lower().endswith("/gettree"):
            self._readable_resources = {
                canonical_address(path)[:-len("/getdata")]
                for path in _tree_strings(response.get("data"))
                if path.lower().endswith("/getdata")
            }
        return response

    def direct_get(self, address: str, *, public_identity: bool = False) -> Any:
        require_read_service(address)
        if public_identity and canonical_address(address) != "/getidentity":
            raise ToolError("Unauthenticated origin read is restricted to getidentity", EXIT_SAFETY)
        url = f"{self.origin if public_identity else self.base_url}/{address.lstrip('/')}"
        headers = {"Accept": "application/json"} if public_identity else self._headers()
        value = self._send(urllib.request.Request(url, headers=headers, method="GET"))
        return self._check_reply(value) if isinstance(value, dict) and "code" in value else value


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
        if not prefix and value.get("type") == "device" and isinstance(identifier, str) and re.fullmatch(
            r"(?:[0-9A-Fa-f]{2}[-:]){5}[0-9A-Fa-f]{2}", identifier
        ):
            # Observed AL1304 gettree root is the device MAC. It is an identity,
            # not a local service namespace (MAC-prefixed requests return 404).
            identifier = None
        next_prefix = prefix
        if isinstance(identifier, str) and identifier:
            next_prefix = f"{prefix.rstrip('/')}/{identifier}" if prefix else "/" + identifier.lstrip("/")
            if "/" in next_prefix:
                result.append(next_prefix)
        for key, item in value.items():
            if key not in {"adr", "address", "identifier"}:
                result.extend(_tree_strings(item, next_prefix))
    return result


def discover_services(client: IoTCoreClient, port: int,
                      port_path: str | None = None) -> dict[str, Any]:
    response = client.call("gettree")
    candidates = sorted({canonical_address(path) for path in _tree_strings(response.get("data"))})
    # Port identifiers are matched as complete path components, never suffixes
    # across the master. An alternative model layout needs an explicit path
    # obtained from its tree/profile; it is still checked against this tree.
    if port_path:
        root = canonical_address(port_path).rstrip("/")
        labelled_ports = re.findall(r"/port\[(\d+)\](?:/|$)", root, re.I)
        if labelled_ports and any(int(label) != port for label in labelled_ports):
            raise ToolError("Explicit port path conflicts with --port", EXIT_SAFETY)
        roots = [root] if any(path == root or path.startswith(root + "/") for path in candidates) else []
    else:
        roots = sorted({match.group(1) for path in candidates
                        if (match := re.match(r"^(.*/port\[" + str(port) + r"\])(?:/|$)", path, re.I))})
    scoped = [path for path in candidates if len(roots) == 1 and path.startswith(roots[0] + "/")]
    if port_path and any(int(label) != port for path in scoped
                         for label in re.findall(r"/port\[(\d+)\](?:/|$)", path, re.I)):
        raise ToolError("Explicit port path includes a different labelled port", EXIT_SAFETY)
    # Identity and data must belong to the same sensor subtree. Two devices
    # below a selected port are ambiguous even when only one has a PDOut.
    device_roots = sorted({path[:-len(suffix)] for path in scoped
                           for name, suffix in SERVICE_SUFFIXES.items()
                           if name != "getdatamulti" and path.lower().endswith(suffix)})
    typical = typical_services(port)
    services: dict[str, Any] = {}
    for logical, usual in typical.items():
        suffix = SERVICE_SUFFIXES[logical]
        matches = [
            value
            for value in (candidates if logical == "getdatamulti" else scoped)
            if value.rstrip("/").lower().endswith(suffix.lower())
            and (logical == "getdatamulti" or len(device_roots) == 1)
        ]
        actual = matches[0] if len(matches) == 1 else None
        services[logical] = {
            "logical_service": logical,
            "typical_path": usual,
            "actual_path": actual,
            "discovered": actual is not None,
            "ambiguous_matches": matches if len(matches) > 1 else [],
        }
    return {"port": port, "port_roots": roots, "device_roots": device_roots,
            "services": services, "tree": response}


def read_master_identity(client: IoTCoreClient,
                         discovery: dict[str, Any] | None = None) -> dict[str, Any]:
    """Report only exact, uniquely discovered master identity fields.

    No master model, firmware or serial is inferred from a sensor identity.
    Unknown firmware layouts stay unknown until a profile/capture supplies them.
    """
    tree = discovery["tree"] if discovery else client.call("gettree")
    candidates = sorted({canonical_address(path) for path in _tree_strings(tree.get("data"))})
    root = tree.get("data", {})
    namespace = root.get("identifier") if isinstance(root, dict) and root.get("type") == "device" else None
    bases = ["/deviceinfo/"]
    if isinstance(namespace, str) and re.fullmatch(r"ifm-AL1590-\d+", namespace):
        bases.append(f"/{namespace.lower()}/deviceinfo/")
    aliases = {"serial_number": {"serialnumber"}, "product_id": {"productcode", "productname"},
               "firmware": {"swrevision", "firmwarerevision", "firmwareversion", "softwareversion"},
               "hardware": {"hwrevision", "hardwarerevision", "hardwareversion"}}
    if len(bases) == 2:
        aliases["product_id"] = {"productcode"}
    fields, evidence = {}, {}
    for field, names in aliases.items():
        matches = [path for path in candidates if len(path.split("/")) >= 3
                   and any(path.lower().startswith(base) for base in bases)
                   and path.lower().split("/")[-1] == "getdata"
                   and path.lower().split("/")[-2] in names
                   and not re.search(r"/(?:port\[\d+\]|iolinkdevice)(?:/|$)", path, re.I)]
        # Also exclude a profile-selected nonstandard sensor/port subtree.
        if discovery:
            matches = [path for path in matches if not any(path.startswith(root + "/")
                       for root in discovery.get("port_roots", []))]
        evidence[field] = {"matches": matches, "status": "discovered" if len(matches) == 1 else "unknown"}
        if len(matches) == 1:
            fields[field] = unwrap_value(client.call(matches[0]))
    return {"identity": fields, "evidence": evidence}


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
    if discovery is None:
        discovery = discover_services(client, port)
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
    # AL1304 batch reads use data-resource paths; getdata service addresses can
    # return an empty map with service code 200. Preserve exact discovered scope.
    paths = [path[:-len("/getdata")] if path.lower().endswith("/getdata") else path
             for path in paths]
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
        "--expected-master-serial": args.expected_master_serial,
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
    master = read_master_identity(client, discovery)
    if str(master["identity"].get("serial_number", "")) != args.expected_master_serial:
        raise ToolError("Master serial does not match the approved target", EXIT_SAFETY,
                        {"master": master})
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
    # Keep the existing sensor identity output; the backup additionally binds it
    # to the master, physical port and actual discovered sensor subtree.
    return {**identity, "master": master["identity"], "port": args.port,
            "port_root": discovery["port_roots"][0],
            "device_root": discovery["device_roots"][0]}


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
    subparser.add_argument("--expected-master-serial")
    subparser.add_argument("--confirm-product")
    subparser.add_argument("--backup-file", type=Path)
    subparser.add_argument("--confirm-maintenance-window", action="store_true")
    subparser.add_argument("--confirm-no-fieldbus-owner", action="store_true")


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser(description=__doc__)
    result.add_argument("--base-url", required=True, help="Master endpoint, optionally /addbatch")
    result.add_argument("--timeout", type=float, default=5.0)
    result.add_argument("--port", type=int, default=1)
    result.add_argument("--port-path", help="Exact port root from the model profile/live tree")
    result.add_argument("--ca-file", type=Path)
    result.add_argument(
        "--auth-mode", choices=("none", "ifm-json", "basic", "bearer"), default="none"
    )
    result.add_argument(
        "--code-format", choices=("auto", "string", "numeric"), default="auto"
    )
    commands = result.add_subparsers(dest="command", required=True)

    commands.add_parser("identity")
    commands.add_parser("master-identity")
    commands.add_parser("api-identity", help="Read /getidentity without requiring tree access")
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
) -> dict[str, Any]:
    return envelope(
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
                "--expected-master-serial",
                "--confirm-product",
                "--backup-file",
                "--confirm-maintenance-window",
                "--confirm-no-fieldbus-owner",
            ],
        },
        diagnostics=["Static validation passed. No network write was sent."],
        sources=profile.get("sources") or SOURCE_URLS,
    )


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


def execute(args: argparse.Namespace, *, client: IoTCoreClient | None = None) -> dict[str, Any]:
    """Execute a parsed request without writing to protocol stdout."""
    operation = args.command
    target = {"base_url": args.base_url, "port": args.port}
    validate_port(args.port)
    client = client or IoTCoreClient(
        args.base_url,
        args.timeout,
        ca_file=args.ca_file,
        auth_mode=args.auth_mode,
        code_format=args.code_format,
    )
    identity: Any = None

    if operation == "identity":
        identity = read_identity(client, args.port, discover_services(client, args.port, args.port_path))
        data: Any = identity
    elif operation == "master-identity":
        data = read_master_identity(client, discover_services(client, args.port, args.port_path))
        identity = data["identity"]
    elif operation == "api-identity":
        data = client.call("/getidentity")
    elif operation == "tree":
        data = client.call("gettree")
    elif operation == "discover":
        data = discover_services(client, args.port, args.port_path)
    elif operation == "querytree":
        data = client.call("/querytree", parse_json_argument(args.data))
    elif operation == "pdin":
        data = client.call(require_service(discover_services(client, args.port, args.port_path), "pdin_read"))
    elif operation == "get":
        data = client.direct_get(args.address)
    elif operation == "call":
        data = client.call(args.address, parse_json_argument(args.data))
    elif operation == "isdu-read":
        data = client.call(
            require_service(discover_services(client, args.port, args.port_path), "isdu_read"),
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

        discovery = discover_services(client, args.port, args.port_path)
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
        # Recheck identity after the pre-read before dispatching exactly once.
        current_identity = mutation_gate(args, client, profile, discovery)
        if current_identity != identity:
            raise ToolError("Target identity changed after pre-read", EXIT_SAFETY)
        write_response = client.call(write_path, request_data, mutation=True,
                                     _authorization=_GUARDED_MUTATION)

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
    return envelope(
        ok=True, operation=operation, target=target, identity=identity,
        data=data, sources=SOURCE_URLS,
    )


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    try:
        emit(execute(args))
        return 0
    except ToolError as exc:
        return fail(args.command, exc, target={"base_url": args.base_url, "port": args.port})

if __name__ == "__main__":
    sys.exit(main())
