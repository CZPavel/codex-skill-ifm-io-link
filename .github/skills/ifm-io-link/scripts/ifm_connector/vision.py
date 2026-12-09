"""Bounded O2x5xx XML-RPC and PCIC transport, based on the official ifm SDK.

No vendor SDK dependency is required. Commands are serialized per connection.
Configuration exports remain opaque archives. No firmware or network setter is
exposed by this adapter because those workflows need separate preflight evidence.
"""
from __future__ import annotations

import base64
from collections import deque
from contextlib import contextmanager
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import socket
import struct
import threading
import time
import urllib.parse
import urllib.request
import uuid
import xmlrpc.client


MAIN_PATH = "/api/rpc/v1/com.ifm.efector/"
MAX_FRAME = 64 * 1024 * 1024
MUTATIONS = frozenset({"application-auto-imager", "application-copy", "application-activate", "application-delete",
                       "application-set", "application-import", "restore", "trigger", "monitor"})


def utc_now():
    return datetime.now(timezone.utc).isoformat()


def discover(interface, timeout=2.0, broadcast="255.255.255.255"):
    """One UDP discovery on an explicitly selected local IPv4 interface."""
    socket.inet_aton(interface)
    if not 0 < float(timeout) <= 30:
        raise ValueError("Discovery timeout must be greater than zero and at most 30 seconds")
    devices = {}
    deadline = time.monotonic() + float(timeout)
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind((interface, 3321))
        sock.sendto(bytes.fromhex("1020efcf0cf90000"), (broadcast, 3321))
        while time.monotonic() < deadline:
            sock.settimeout(max(0.001, deadline - time.monotonic()))
            try:
                response, peer = sock.recvfrom(1024)
            except socket.timeout:
                break
            if len(response) < 104 or response[:4] != bytes.fromhex("19111981"):
                continue
            mac = ":".join(f"{byte:02x}" for byte in response[32:38])
            devices[mac] = {
                "host": socket.inet_ntoa(response[4:8]),
                "gateway": socket.inet_ntoa(response[8:12]),
                "mask": socket.inet_ntoa(response[12:16]),
                "rpc_port": struct.unpack(">H", response[16:18])[0],
                "vendor_id": struct.unpack(">H", response[18:20])[0],
                "device_id": struct.unpack(">H", response[20:22])[0],
                "mac": mac, "flags": struct.unpack(">H", response[38:40])[0],
                "model": response[40:46].decode("utf-8", "replace").rstrip("\0"),
                "name": response[104:].decode("utf-8", "replace").rstrip("\0"),
                "response_peer": peer[0],
            }
    return {"interface": interface, "devices": list(devices.values()), "timestamp": utc_now()}


class _Transport(xmlrpc.client.Transport):
    def __init__(self, timeout):
        super().__init__(use_builtin_types=True)
        self.timeout = timeout

    def make_connection(self, host):
        if self._connection and self._connection[0] == host:
            return self._connection[1]
        self._connection = host, http.client.HTTPConnection(host, timeout=self.timeout)
        return self._connection[1]

    def request(self, host, handler, request_body, verbose=False):
        # Transport.request retries a disconnected HTTP request once. A repeated
        # import/save/trigger could mutate twice, so use exactly one attempt.
        return self.single_request(host, handler, request_body, verbose)


class PCICConnection:
    """A single owner for a framed TCP stream with a bounded async queue."""
    def __init__(self, host, port=50010, timeout=5.0):
        self.host, self.port, self.timeout = host, int(port), float(timeout)
        self.socket = None
        self.lock = threading.Lock()
        self.async_messages = deque(maxlen=256)
        self.ticket = 1000

    def __enter__(self):
        self.socket = socket.create_connection((self.host, self.port), self.timeout)
        return self

    def __exit__(self, *_):
        if self.socket:
            self.socket.close()
            self.socket = None

    def _recv(self, length, deadline):
        parts = bytearray()
        while len(parts) < length:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("PCIC response deadline exceeded; request will not be replayed")
            self.socket.settimeout(remaining)
            data = self.socket.recv(min(length - len(parts), 65536))
            if not data:
                raise ConnectionError("PCIC peer closed the connection")
            parts.extend(data)
        return bytes(parts)

    def read_frame(self, deadline):
        header = self._recv(16, deadline)
        if not re.fullmatch(rb"[0-9]{4}L[0-9]{9}\r\n", header):
            raise ValueError("Malformed PCIC frame header")
        length = int(header[5:14])
        if length < 6 or length > MAX_FRAME:
            raise ValueError("PCIC frame length outside supported bounds")
        body = self._recv(length, deadline)
        if body[:4] != header[:4] or body[-2:] != b"\r\n":
            raise ValueError("PCIC frame ticket/trailer mismatch")
        return header[:4].decode("ascii"), body[4:-2]

    def command(self, command):
        if isinstance(command, str):
            command = command.encode("ascii")
        with self.lock:
            self.ticket = 1000 + (self.ticket - 999) % 8000
            ticket = f"{self.ticket:04d}"
            deadline = time.monotonic() + self.timeout
            packet = f"{ticket}L{len(command) + 6:09d}\r\n{ticket}".encode() + command + b"\r\n"
            self.socket.settimeout(self.timeout)
            self.socket.sendall(packet)
            while True:
                received_ticket, payload = self.read_frame(deadline)
                if received_ticket == ticket:
                    if payload.startswith((b"!", b"?")):
                        raise RuntimeError(f"PCIC command rejected: {payload.decode('ascii', 'replace')}")
                    return payload
                self.async_messages.append({"ticket": received_ticket,
                                            "raw_base64": base64.b64encode(payload).decode(),
                                            "timestamp": utc_now()})


def decode_image(payload):
    """Validate Ixx? chunks and preserve image bytes without a decoder dependency."""
    if len(payload) < 9 or not payload[:9].isdigit():
        raise ValueError("Image reply has no nine-digit byte length")
    data = payload[9:]
    if len(data) != int(payload[:9]):
        raise ValueError("Image reply length does not match payload")
    if not data:
        raise ValueError("Image reply contains no chunks")
    images = []
    while data:
        if len(data) < 48:
            raise ValueError("Truncated image chunk header")
        values = struct.unpack_from("<12I", data)
        chunk_type, chunk_size, header_size, version, width, height, pixel_format, timestamp_us, frame_count, status, seconds, nanos = values
        minimum_header = {2: 48, 3: 64}.get(version)
        if minimum_header is None:
            raise ValueError(f"Unsupported image chunk header version {version}")
        if not minimum_header <= header_size <= chunk_size <= len(data):
            raise ValueError("Invalid image chunk boundaries")
        if version == 3 and header_size % 16:
            raise ValueError("Version 3 image header must be aligned to 16 bytes")
        raw = data[header_size:chunk_size]
        # Header v2 pads image data to a 4-byte boundary. The 48-byte
        # fixed header fields, including FRAME_COUNT at 0x20, are specified
        # independently for v2 in manual 11591357/00, section 3.3.
        padding = len(raw) - width * height if chunk_type == 251 else 0
        max_padding = 3 if version == 2 else 15
        if chunk_type == 251 and (padding < 0 or padding > max_padding):
            raise ValueError("Monochrome pixel length does not match dimensions")
        images.append({"chunk_type": chunk_type, "header_version": version,
                       "width": width, "height": height, "pixel_format": pixel_format,
                       "timestamp_us": timestamp_us, "frame_count": frame_count,
                       "status_code": status, "device_seconds": seconds, "device_nanoseconds": nanos,
                       "format": {251: "mono8", 260: "jpeg"}.get(chunk_type, "binary"),
                       "padding_bytes": padding,
                       "data_base64": base64.b64encode(raw).decode(), "bytes": len(raw)})
        data = data[chunk_size:]
    return images


def decode_result(raw, schema=None):
    """Decode JSON or the proven ASCII application-result prefix of a schema.

    Nested model records remain raw fields because their repetition counts and
    contents depend on the exact output configuration of the active application.
    """
    try:
        return json.loads(raw)
    except (ValueError, UnicodeDecodeError):
        pass
    if schema is None:
        return None
    if isinstance(schema, bytes):
        if len(schema) >= 9 and schema[:9].isdigit():
            if len(schema[9:]) != int(schema[:9]):
                raise ValueError("PCIC schema reply length mismatch")
            schema = schema[9:]
        schema = json.loads(schema)
    elif isinstance(schema, str):
        schema = json.loads(schema)
    elements = schema.get("elements", [])
    if schema.get("format", {}).get("dataencoding") != "ascii" or len(elements) < 5:
        return None
    start, delimiter, application_result, following_delimiter = elements[:4]
    end = elements[-1]
    if not (start.get("id") == "start_string" and start.get("type") == "string"
            and delimiter.get("id") == "delimiter" and delimiter.get("type") == "string"
            and application_result.get("id") == "ApplicationDecodingResult"
            and application_result.get("type") == "int16"
            and following_delimiter == delimiter and end.get("id") == "end_string"
            and end.get("type") == "string" and delimiter.get("value")):
        return None
    separator = delimiter["value"]
    text = raw.decode("utf-8")
    prefix, suffix = start["value"] + separator, separator + end["value"]
    if not text.startswith(prefix) or not text.endswith(suffix):
        raise ValueError("Result does not match the active schema's start/end markers")
    fields = text[len(prefix):-len(suffix)].split(separator)
    if not re.fullmatch(r"[+-]?[0-9]+", fields[0]):
        raise ValueError("ApplicationDecodingResult is not an integer")
    value = int(fields[0])
    if not -32768 <= value <= 32767:
        raise ValueError("ApplicationDecodingResult is outside int16 range")
    return {"format": "ifm-ascii", "ApplicationDecodingResult": value,
            "remaining_fields": fields[1:],
            "interpretation_scope": "ApplicationDecodingResult prefix; model records remain schema-dependent raw fields"}


class O2DAdapter:
    def __init__(self, config):
        self.config = dict(config)
        self.host = config["host"]
        if not isinstance(self.host, str) or any(c in self.host for c in "/@?#"):
            raise ValueError("Camera host must be a hostname or IPv4 address")
        self.rpc_port = int(config.get("rpc_port", 80))
        self.pcic_port = int(config.get("pcic_port", 50010))
        self.timeout = float(config.get("timeout", 5))
        if not 0 < self.timeout <= 300:
            raise ValueError("Camera timeout must be greater than zero and at most 300 seconds")
        self.origin = f"http://{self.host}:{self.rpc_port}"
        self.source = config.get("source", "live")
        self._mutation = None

    def capabilities(self):
        from .auto_imager import VERIFIED_FIRMWARE

        return {"backend": "o2d", "model_scope": ["O2D542"],
                "operations": ["identity", "diagnostics", "doctor", "applications", "application-read", "backup",
                               "result", "image", *sorted(MUTATIONS)],
                "protocols": ["XML-RPC v1", "PCIC v3"],
                "evidence": {
                    "doctor": {"implemented": True, "offline_tested": True},
                    "trigger_image": {"implemented": True, "offline_tested": True,
                                      "live_firmware_o2d542_aa": ["1.25.9509", "1.33.30"]},
                    "application-auto-imager": {"implemented": True, "offline_tested": True,
                                                "live_firmware_o2d542_aa": sorted(VERIFIED_FIRMWARE)},
                },
                "limitations": ["Network changes and firmware flash require separately verified workflows",
                                "Tool-specific contour editor is outside this API",
                                "Result parsing depends on the configured PCIC schema"]}

    def _rpc(self, path, method, *args):
        if self._mutation is not None and method in {"importConfig", "importApplication", "setParameter", "save", "switchApplication", "copyApplication", "deleteApplication", "changeNameAndDescription", "startCalculateAutofocus", "startCalculateExposureTime"}:
            self._mutation["phase"] = method + "_request_sent"
            self._mutation["request_sent"] = True
        transport = _Transport(self.timeout)
        proxy = xmlrpc.client.ServerProxy(self.origin + path, transport=transport,
                                         allow_none=True, use_builtin_types=True)
        try:
            return getattr(proxy, method)(*args)
        finally:
            transport.close()

    def identity(self):
        params = self._rpc(MAIN_PATH, "getAllParameters")
        model = params.get("ArticleNumber", params.get("DeviceType", ""))
        serial = params.get("SerialNumber", params.get("Serial", ""))
        hardware = self._rpc(MAIN_PATH, "getHWInfo")
        mac = params.get("MACAddress", params.get("MAC", params.get("MacAddress", hardware.get("MACAddress", ""))))
        return {"model": str(model), "serial": str(serial), "mac": str(mac),
                "parameters": params, "software": self._rpc(MAIN_PATH, "getSWVersion"),
                "hardware": hardware, "source": self.source,
                "timestamp": utc_now()}

    def _authorize(self, operation):
        permissions = self.config.get("permissions", {})
        if not permissions.get("write") or operation not in permissions.get("operations", []):
            raise PermissionError(f"Write operation {operation} is not authorized for this target")
        expected_model = permissions.get("model")
        expected_serial, expected_mac = permissions.get("serial"), permissions.get("mac")
        if expected_model != "O2D542" or not (expected_serial or expected_mac):
            raise PermissionError("Camera write requires O2D542 and an exact serial or MAC identity pin")
        identity = self.identity()
        if identity["model"] != expected_model:
            raise PermissionError("Camera model does not match the authorized identity")
        if expected_serial and identity["serial"] != str(expected_serial):
            raise PermissionError("Camera serial does not match the authorized identity")
        if expected_mac:
            mac_pattern = r"(?:[0-9a-f]{12}|[0-9a-f]{2}(?::[0-9a-f]{2}){5}|[0-9a-f]{2}(?:-[0-9a-f]{2}){5})"
            expected_mac = str(expected_mac).lower()
            actual_mac = identity["mac"].lower()
            if not re.fullmatch(mac_pattern, expected_mac) or not re.fullmatch(mac_pattern, actual_mac):
                raise PermissionError("Authorized and reported MAC must each contain a valid six-byte MAC address")
            if expected_mac.replace(":", "").replace("-", "") != actual_mac.replace(":", "").replace("-", ""):
                raise PermissionError("Camera MAC does not match the authorized identity")
        return identity

    @contextmanager
    def _session(self, edit=False):
        password = os.environ.get(self.config.get("password_env", "IFM_O2D_PASSWORD"), "")
        session_id = self._rpc(MAIN_PATH, "requestSession", password, uuid.uuid4().hex)
        if not re.fullmatch(r"[0-9a-fA-F]{32}", str(session_id)):
            raise ValueError("Camera returned an invalid session ID")
        path = MAIN_PATH + f"session_{session_id}/"
        editing = False
        try:
            self._rpc(path, "heartbeat", 30)
            if edit:
                self._rpc(path, "setOperatingMode", 1)
                editing = True
            yield path
        finally:
            # Never suppress cleanup failure after an otherwise successful call.
            # During a primary exception preserve it and attach cleanup evidence.
            import sys
            primary = sys.exc_info()[1]
            errors = []
            cleanup = {"return_to_run": "NOT_REQUIRED", "cancel_session": "NOT_RUN"}
            if editing:
                try:
                    self._rpc(path, "setOperatingMode", 0)
                    cleanup["return_to_run"] = "PASS"
                except Exception as error:
                    cleanup["return_to_run"] = "FAIL"
                    errors.append(error)
            try:
                self._rpc(path, "cancelSession")
                cleanup["cancel_session"] = "PASS"
            except Exception as error:
                cleanup["cancel_session"] = "FAIL"
                errors.append(error)
            if self._mutation is not None:
                self._mutation["session_cleanup"] = cleanup
            if errors:
                message = "Session cleanup failed: " + ", ".join(str(error) for error in errors)
                if primary:
                    primary.add_note(message)
                else:
                    raise RuntimeError(message)

    def _wait(self, path, method, complete=1.0, no_progress_fault=None):
        deadline = time.monotonic() + self.timeout
        while True:
            try:
                progress = self._rpc(path, method)
            except xmlrpc.client.Fault as error:
                if error.faultCode == no_progress_fault:
                    return
                raise
            if float(progress) >= complete:
                return
            if time.monotonic() >= deadline:
                raise TimeoutError(f"{method} deadline exceeded; verify actual device state before repeating")
            if "session_" in path:
                self._rpc(path.split("/edit/")[0].rstrip("/") + "/", "heartbeat", 30)
            time.sleep(min(0.1, max(0, deadline - time.monotonic())))

    def _export_bytes(self, value):
        if isinstance(value, xmlrpc.client.Binary):
            value = value.data
        if isinstance(value, bytes):
            data = value
        elif isinstance(value, str):
            # Some firmware returns a temporary HTTP download URL. Restrict
            # resolution to this camera and preserve finite download limits.
            if value.startswith(("http://", "https://", "/")):
                url = urllib.parse.urljoin(self.origin, value)
                if urllib.parse.urlsplit(url).netloc != urllib.parse.urlsplit(self.origin).netloc:
                    raise ValueError("Export download URL points away from the identified camera")
                with urllib.request.urlopen(url, timeout=self.timeout) as response:
                    data = response.read(MAX_FRAME + 1)
            else:
                data = value.encode("latin-1")
        else:
            raise ValueError("Unsupported export response type")
        if not data or len(data) > MAX_FRAME or not data.startswith(b"PK"):
            raise ValueError("Export is not a nonempty supported ZIP archive")
        import io
        import zipfile
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            if not archive.namelist() or archive.testzip() is not None:
                raise ValueError("Export archive is empty or corrupt")
        return data

    def backup(self, directory):
        directory = Path(directory).expanduser().resolve()
        directory.mkdir(parents=True, exist_ok=False)
        identity = self.identity()
        applications = self._rpc(MAIN_PATH, "getApplicationList")
        files = []
        with self._session() as session:
            exports = [("device.o2d5xxcfg", "exportConfig", ())]
            exports.extend((f"application-{int(app['Index']):02d}.o2d5xxapp", "exportApplication",
                            (int(app["Index"]),)) for app in applications)
            for name, method, args in exports:
                self._rpc(session, "heartbeat", 30)
                value = self._rpc(session, method, *args)
                self._wait(session, "getExportProgress", no_progress_fault=101110)
                data = self._export_bytes(value)
                (directory / name).write_bytes(data)
                self._rpc(session, "cleanupExport")
                files.append({"name": name, "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()})
        manifest = {"timestamp": utc_now(), "identity": identity, "applications": applications,
                    "files": files, "source": self.source,
                    "scope": "Native exportConfig and each exportApplication archive; opaque vendor format",
                    "restore_verified": False}
        (directory / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        return {"path": str(directory), "manifest": manifest}

    def _prebackup(self, args):
        root = args.get("backup_dir", self.config.get("backup_dir"))
        if not root:
            raise ValueError("Persistent camera change requires backup_dir for an automatic pre-change export")
        return self.backup(Path(root) / (datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ-") + uuid.uuid4().hex[:8]))

    def application_read(self, index):
        with self._session() as session:
            details = self._rpc(session, "getApplicationDetails", int(index))
        if isinstance(details, str):
            details = json.loads(details)
        return {"index": int(index), "details": details}

    @contextmanager
    def _application(self, index):
        with self._session(edit=True) as session:
            edit = session + "edit/"
            self._rpc(edit, "editApplication", int(index))
            try:
                yield session, edit + "application/"
            finally:
                import sys
                primary = sys.exc_info()[1]
                try:
                    self._rpc(edit, "stopEditingApplication")
                    if self._mutation is not None:
                        self._mutation["stop_editing"] = "PASS"
                except Exception as error:
                    if self._mutation is not None:
                        self._mutation["stop_editing"] = "FAIL"
                    if primary:
                        primary.add_note("Stop editing application failed: " + str(error))
                    else:
                        raise

    def _pcic(self):
        return PCICConnection(self.host, self.pcic_port, self.timeout)

    @staticmethod
    def _stats(payload):
        parts = payload.decode("ascii").split("\t")
        if len(parts) != 3 or not all(part.isdigit() for part in parts):
            raise ValueError("Unrecognized PCIC S? statistics response")
        return {"count": int(parts[0]), "ok": int(parts[1]), "nok": int(parts[2])}

    def trigger(self, image=False, image_id=1):
        if int(image_id) not in {1, 2}:
            raise ValueError("Image ID must be 1 (JPEG) or 2 (uncompressed)")
        with self._pcic() as pcic:
            previous_images = None
            previous_image_error = None
            if image:
                try:
                    previous_payload = pcic.command(f"I{int(image_id):02d}?")
                except RuntimeError as error:
                    # A complete rejection frame leaves the connection usable.
                    # A timeout/disconnect before trigger must fail before any
                    # mutation because the stream could be incomplete.
                    previous_image_error = {"type": type(error).__name__, "message": str(error)}
                else:
                    try:
                        previous_images = decode_image(previous_payload)
                    except ValueError as error:
                        previous_image_error = {"type": type(error).__name__, "message": str(error)}
            before = self._stats(pcic.command("S?"))
            raw = pcic.command("T?")
            after = self._stats(pcic.command("S?"))
            # A synchronous reply belongs to this command. A changed counter
            # additionally proves new acquisition under exclusive triggering.
            delta = after["count"] - before["count"]
            valid = delta == 1
            result = {"accepted": True, "completed": valid, "valid": valid,
                      "counter_before": before["count"], "counter": after["count"], "counter_delta": delta,
                      "ok": (True if after["ok"] - before["ok"] == 1 and after["nok"] == before["nok"] else
                             (False if after["nok"] - before["nok"] == 1 and after["ok"] == before["ok"] else None)) if valid else None,
                      "raw_base64": base64.b64encode(raw).decode(),
                      "raw_text": raw.decode("utf-8", "replace"), "statistics": after,
                      "correlation": "Single serialized T? reply and S? counter delta exactly +1; other trigger sources must be quiescent",
                      "source": self.source, "timestamp": utc_now(), "timestamp_origin": "host_receive"}
            try:
                result["decoded"] = decode_result(raw)
                if result["decoded"] is None:
                    result["decoded"] = decode_result(raw, pcic.command("C?"))
            except Exception as error:
                result["decoded"] = None
                result["decode_error"] = {"type": type(error).__name__, "message": str(error)}
            if image and valid:
                result["image_before"] = [{key: value for key, value in item.items() if key != "data_base64"}
                                          for item in previous_images or []]
                if previous_image_error:
                    result["image_before_error"] = previous_image_error
                try:
                    result["images"] = decode_image(pcic.command(f"I{int(image_id):02d}?"))
                    result["image_matches_counter"] = all(item["frame_count"] == after["count"] for item in result["images"])
                    comparable = bool(previous_images) and len(previous_images) == len(result["images"])
                    result["image_fresh"] = comparable and all(
                        current["chunk_type"] == previous["chunk_type"] and
                        (current["frame_count"] - previous["frame_count"]) % (2 ** 32) == 1 and
                        (current["device_seconds"], current["device_nanoseconds"]) >
                        (previous["device_seconds"], previous["device_nanoseconds"])
                        for previous, current in zip(previous_images or [], result["images"]))
                    result["image_correlated"] = result["image_fresh"] and all(
                        item["status_code"] == 0 for item in result["images"])
                    result["image_correlation"] = (
                        "Ixx? bracket on the same connection: image frame delta +1, increasing device timestamp, "
                        "zero image status and application S? delta +1; other trigger sources must be quiescent")
                    if not comparable:
                        result["image_correlation_limitation"] = "No comparable pre-trigger image was available"
                except Exception as error:
                    result["images"] = []
                    result["image_matches_counter"] = False
                    result["image_fresh"] = False
                    result["image_correlated"] = False
                    result["image_error"] = {"type": type(error).__name__, "message": str(error)}
            result["async_messages"] = list(pcic.async_messages)
            if not valid:
                result["limitation"] = "Statistics delta is not exactly +1; this acquisition cannot be correlated uniquely"
            return result

    def execute(self, operation, args=None):
        self._mutation = None
        try:
            return self._execute(operation, args)
        except Exception as error:
            context = self._mutation
            if context is not None and context.get("request_sent"):
                uncertain = isinstance(error, (TimeoutError, ConnectionError, OSError))
                error.operation_context = {**context, "outcome": "unknown" if uncertain else "verification_failed",
                                           "retry_safe": False,
                                           "next_action": "Read actual application and parameter state before any further mutation"}
            raise
        finally:
            self._mutation = None

    def doctor(self, interface=None):
        report = {"configured_host": self.host, "rpc_port": self.rpc_port,
                  "pcic_port": self.pcic_port, "source": self.source, "reachable": False}
        if interface:
            report["discovery"] = discover(interface, timeout=min(self.timeout, 3))
            expected = self.config.get("permissions", {})
            matches = [item for item in report["discovery"]["devices"]
                       if expected.get("mac") and item["mac"].replace(":", "").lower()
                       == str(expected["mac"]).replace(":", "").replace("-", "").lower()]
            report["identity_matches"] = matches
            report["configured_address_matches_discovery"] = any(item["host"] == self.host for item in matches) if matches else None
        try:
            identity = self.identity()
            report.update(reachable=True, identity=identity)
            report["applications"] = self._rpc(MAIN_PATH, "getApplicationList")
            report["application_state"] = "no_application" if not report["applications"] else "applications_present"
            expected = self.config.get("permissions", {})
            report["identity_matches_configuration"] = all(
                str(identity.get(key, "")).lower().replace(":", "").replace("-", "")
                == str(expected[key]).lower().replace(":", "").replace("-", "")
                for key in ("model", "serial", "mac") if expected.get(key))
        except (OSError, xmlrpc.client.Error) as error:
            report["transport_error"] = str(error)
            report["guidance"] = "Verify the laboratory interface/subnet and discovered MAC. A temporary Vision Assistant address expires on reboot. Update the named target only after confirming the same device."
        return report

    def _execute(self, operation, args=None):
        args = dict(args or {})
        if operation not in self.capabilities()["operations"]:
            raise ValueError(f"Unsupported O2D operation {operation}")
        if operation == "identity":
            return self.identity()
        if operation == "doctor":
            return self.doctor(args.get("interface"))
        if operation == "applications":
            return {"applications": self._rpc(MAIN_PATH, "getApplicationList")}
        if operation == "diagnostics":
            with self._pcic() as pcic:
                values = {}
                for key, command in [("network", "G?"), ("error", "E?"), ("commands", "H?"),
                                     ("schema", "C?"), ("applications", "A?"), ("statistics", "S?")]:
                    try:
                        values[key] = pcic.command(command).decode("utf-8", "replace")
                    except RuntimeError as error:
                        values[key] = {"available": False, "error": str(error)}
            applications = self._rpc(MAIN_PATH, "getApplicationList")
            return {"identity": self.identity(), "pcic": values, "applications": applications,
                    "application_state": "no_application" if not applications else "applications_present",
                    "source": self.source, "timestamp": utc_now()}
        if operation == "backup":
            return self.backup(args["path"])
        if operation == "application-read":
            return self.application_read(args["index"])
        if operation == "result":
            with self._pcic() as pcic:
                statistics = self._stats(pcic.command("S?"))
            return {"statistics": statistics, "valid": False, "fresh": False, "source": self.source,
                    "limitation": "S? provides accumulated counters; use trigger for a correlated fresh raw result",
                    "timestamp": utc_now()}
        if operation == "image":
            with self._pcic() as pcic:
                images = decode_image(pcic.command(f"I{int(args.get('image_id', 1)):02d}?"))
            return {"images": images, "fresh": False, "source": self.source, "timestamp": utc_now()}
        if not args.get("apply", False):
            plan = {"operation": operation, "apply": False, "arguments": args,
                    "identity": self.identity(), "requires": "Exact identity permission and apply=true"}
            if "index" in args and operation in {"application-set", "application-copy", "application-delete"}:
                plan["before"] = self.application_read(args["index"])
            return plan
        authorized_identity = self._authorize(operation)
        if operation in {"trigger", "monitor"}:
            application = authorized_identity["parameters"].get("ActiveApplication")
            if application is not None and str(application) in {"", "0", "-1"}:
                raise ValueError("The camera has no active application")
            context = {"identity": {key: authorized_identity[key] for key in ("model", "serial", "mac")},
                       "application": {"index": application, "imager_index": int(args.get("image_id", 1))}}
        if operation == "trigger":
            return {**self.trigger(bool(args.get("image", False)), args.get("image_id", 1)), **context}
        if operation == "monitor":
            count, interval = int(args.get("count", 20)), float(args.get("interval", 0.1))
            if not 1 <= count <= 100 or not 0 <= interval <= 10:
                raise ValueError("Monitor requires 1..100 triggers and interval 0..10 seconds")
            duration = float(args.get("duration", 300))
            if not 0 < duration <= 600:
                raise ValueError("Monitor duration must be greater than zero and at most 600 seconds")
            deadline = time.monotonic() + duration
            results = []
            for index in range(count):
                if time.monotonic() >= deadline:
                    break
                results.append(self.trigger(bool(args.get("image", False)), args.get("image_id", 1)))
                if index + 1 < count:
                    time.sleep(min(interval, max(0, deadline - time.monotonic())))
            return {**context, "results": results, "count": len(results), "requested_count": count,
                    "duration_limit_reached": len(results) < count,
                    "valid": bool(results) and all(item["valid"] for item in results)}
        if operation == "application-auto-imager":
            from .auto_imager import verify_request
            verify_request(authorized_identity, args)
        backup = self._prebackup(args)
        self._mutation = {"operation": operation,
                          "identity": {key: authorized_identity[key] for key in ("model", "serial", "mac")},
                          "phase": "backup_complete", "backup_path": backup["path"],
                          "request_sent": False, "session_cleanup": {"cancel_session": "NOT_REQUIRED"}}
        if operation == "application-auto-imager":
            from .auto_imager import run
            result = run(self, args)
            result["backup"] = backup["path"]
            return result
        if operation == "application-activate":
            self._rpc(MAIN_PATH, "switchApplication", int(args["index"]))
            self._wait(MAIN_PATH, "isConfigurationDone")
            return {"applications": self._rpc(MAIN_PATH, "getApplicationList"), "backup": backup["path"]}
        if operation in {"restore", "application-import"}:
            data = Path(args["path"]).read_bytes()
            self._export_bytes(data)
            with self._session() as session:
                encoded = base64.b64encode(data).decode("ascii")
                if operation == "restore":
                    flags = int(args.get("flags", 0x11))
                    if flags not in {1, 16, 17}:
                        raise ValueError("Restore flags support global/application settings only; network requires separate workflow")
                    self._rpc(session, "importConfig", encoded, flags)
                    index = None
                else:
                    index = int(self._rpc(session, "importApplication", encoded))
                self._wait(session, "getImportProgress", no_progress_fault=101107)
            self._wait(MAIN_PATH, "isConfigurationDone")
            return {"index": index, "applications": self._rpc(MAIN_PATH, "getApplicationList"),
                    "import_completed": True, "behavior_verified": False, "backup": backup["path"]}
        if operation in {"application-copy", "application-delete"}:
            with self._session(edit=True) as session:
                edit = session + "edit/"
                index = int(args["index"])
                if operation == "application-copy":
                    index = int(self._rpc(edit, "copyApplication", index))
                    if args.get("name"):
                        self._rpc(edit, "changeNameAndDescription", index, args["name"], args.get("description", ""))
                else:
                    self._rpc(edit, "deleteApplication", index)
            return {"index": index, "applications": self._rpc(MAIN_PATH, "getApplicationList"), "backup": backup["path"]}
        if operation == "application-set":
            parameters = args.get("parameters")
            if not isinstance(parameters, dict) or not parameters:
                raise ValueError("parameters must be a nonempty object")
            with self._application(args["index"]) as (session, application):
                path = application
                if "imager_index" in args:
                    path += f"imager_{int(args['imager_index']):03d}/"
                before = self._rpc(path, "getAllParameters")
                limits = self._rpc(path, "getAllParameterLimits")
                if any(name not in before for name in parameters):
                    raise ValueError("Parameter is absent from the actual camera object")
                requested = {name: value if isinstance(value, str) else json.dumps(value, separators=(",", ":"))
                             for name, value in parameters.items()}
                # Check all reported limits before the first setter so an
                # invalid multi-parameter request cannot be applied halfway.
                for name, value in requested.items():
                    constraint = limits.get(name, {})
                    if "values" in constraint and value not in [str(item) for item in constraint["values"]]:
                        raise ValueError(f"{name} is outside the camera's allowed values")
                    for bound_name in ("min", "max"):
                        if bound_name not in constraint:
                            continue
                        try:
                            bound = Decimal(str(constraint[bound_name]))
                        except InvalidOperation:
                            continue
                        if not bound.is_finite():
                            continue
                        try:
                            numeric = Decimal(value)
                        except InvalidOperation as error:
                            raise ValueError(f"{name} must be numeric within reported limits") from error
                        if (not numeric.is_finite() or (bound_name == "min" and numeric < bound)
                                or (bound_name == "max" and numeric > bound)):
                            raise ValueError(f"{name} is outside limits reported by the camera")
                for name, value in requested.items():
                    self._rpc(session, "heartbeat", 30)
                    self._rpc(path, "setParameter", name, value)
                validation = self._rpc(application, "validate")
                if validation:
                    raise ValueError(f"Application validation failed: {validation}")
                self._rpc(application, "save")
                self._wait(MAIN_PATH, "isConfigurationDone")
                after = self._rpc(path, "getAllParameters")
                mismatched = [name for name, value in requested.items() if str(after.get(name)) != value]
                if mismatched:
                    raise RuntimeError("Saved parameter readback differs from requested values: " + ", ".join(mismatched))
            return {"index": int(args["index"]), "before": before, "after": after,
                    "limits": limits, "validation": validation, "backup": backup["path"],
                    "persisted_readback": self.application_read(args["index"])}
        raise ValueError(f"Unsupported O2D operation {operation}")
