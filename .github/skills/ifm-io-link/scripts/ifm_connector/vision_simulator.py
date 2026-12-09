"""Deterministic O2D542 XML-RPC/PCIC subset for connector integration tests.

This models transport and selected state transitions. Image bytes are a labelled
synthetic 8x6 monochrome pattern. It does not model optical inspection or PROFINET.
"""
from __future__ import annotations

import base64
import copy
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import socketserver
import struct
import threading
import time
import uuid
import xmlrpc.client
import zipfile

from .vision import MAIN_PATH, MAX_FRAME, MUTATIONS


def _archive(document):
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("SIMULATOR.json", json.dumps(document, sort_keys=True))
    return output.getvalue()


def _unarchive(encoded):
    if isinstance(encoded, xmlrpc.client.Binary):
        raw = encoded.data
    elif isinstance(encoded, bytes):
        raw = encoded
    else:
        raw = base64.b64decode(encoded, validate=True)
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        return json.loads(archive.read("SIMULATOR.json"))


class VisionState:
    def __init__(self, scenario="normal"):
        self.lock = threading.RLock()
        self.scenario = scenario
        self.parameters = {"ArticleNumber": "O2D542", "SerialNumber": "SIM-O2D542-001",
                           "MACAddress": "02:00:00:00:05:42", "DeviceType": "O2D5xx",
                           "Name": "IFM connector simulator", "ActiveApplication": "1",
                           "OperatingMode": "0", "IPAddress": "127.0.0.1", "DHCP": "0"}
        self.applications = {1: {"Index": 1, "Id": "sim-app-1", "Name": "Synthetic inspection",
                                "Description": "Deterministic simulator, no optical algorithm",
                                "TriggerMode": "2", "PcicTcpResultSchema": '{"synthetic":true}',
                                "LogicGraph": '{"synthetic":true}',
                                "FocusDistance": "0.5", "HWROI": "{\"x\":0,\"y\":0,\"width\":1280,\"height\":960}",
                                "imagers": {1: {"Id": "1", "Name": "Synthetic imager", "Type": "normal",
                                                "ExposureTime": "1000", "AnalogGainFactor": "1", "QualityCheckConfig": "{}"}}}}
        self.active = 1
        self.session = None
        self.editing = None
        self.shadow = None
        self.count = self.ok = self.nok = 0
        self.last = None
        self.last_image = None
        self.saved_exports = 0

    def app_list(self):
        return [{"Index": index, "Id": app["Id"], "Name": app["Name"],
                 "Active": index == self.active} for index, app in sorted(self.applications.items())]

    def _fault(self, message, code=101000):
        raise xmlrpc.client.Fault(code, message)

    def rpc(self, path, method, args):
        with self.lock:
            if self.scenario == "timeout":
                time.sleep(2)
            if path == MAIN_PATH:
                if method == "getAllParameters":
                    result = dict(self.parameters)
                    result["ActiveApplication"] = str(self.active)
                    return result
                if method == "getParameter":
                    return self.rpc(path, "getAllParameters", ())[args[0]]
                if method == "getSWVersion":
                    return {"Firmware": "SIM-1.0", "MainSoftware": "SIM-1.0"}
                if method == "getHWInfo":
                    return {"Model": "O2D542", "Hardware": "SIMULATED", "MACAddress": "02:00:00:00:05:42"}
                if method == "getApplicationList":
                    return self.app_list()
                if method == "isConfigurationDone":
                    return True
                if method == "requestSession":
                    if self.session:
                        self._fault("Another session owns the camera", 101001)
                    self.session = args[1] or uuid.uuid4().hex
                    return self.session
                if method == "switchApplication":
                    if args[0] not in self.applications:
                        self._fault("Application does not exist")
                    self.active = args[0]
                    self.count = self.ok = self.nok = 0
                    return None
                self._fault("Unsupported simulator main method")
            session_path = MAIN_PATH + f"session_{self.session}/"
            if not self.session or not path.startswith(session_path):
                self._fault("Session is absent or invalid", 101002)
            if path == session_path:
                if method == "heartbeat":
                    return 30
                if method == "cancelSession":
                    self.session = None
                    self.editing = self.shadow = None
                    self.parameters["OperatingMode"] = "0"
                    return None
                if method == "setOperatingMode":
                    self.parameters["OperatingMode"] = str(args[0])
                    if args[0] == 0:
                        self.editing = self.shadow = None
                    return None
                if method in {"exportConfig", "exportApplication"}:
                    if method == "exportConfig":
                        document = {"kind": "config", "parameters": self.parameters,
                                    "active": self.active, "applications": self.applications}
                    else:
                        document = {"kind": "application", "application": self.applications[int(args[0])]}
                    self.saved_exports += 1
                    return xmlrpc.client.Binary(_archive(document))
                if method in {"getExportProgress", "getImportProgress"}:
                    return 1.0
                if method == "cleanupExport":
                    return None
                if method == "getApplicationDetails":
                    return json.dumps(self.applications[int(args[0])])
                if method in {"importConfig", "importApplication"}:
                    document = _unarchive(args[0])
                    if method == "importApplication":
                        index = self._next_index()
                        app = document["application"]
                        app["Index"], app["Id"] = index, "sim-import-" + str(index)
                        app["imagers"] = {int(key): val for key, val in app["imagers"].items()}
                        self.applications[index] = app
                    else:
                        flags = int(args[1])
                        if flags & 1:
                            self.parameters.update(document["parameters"])
                        if flags & 16:
                            self.applications = {int(key): val for key, val in document["applications"].items()}
                            for app in self.applications.values():
                                app["imagers"] = {int(key): val for key, val in app["imagers"].items()}
                            self.active = document["active"]
                        index = None
                    if self.scenario == "uncertain-import":
                        # Mutation is applied, response arrives after the client
                        # deadline. Client must reconnect/read state, never retry.
                        time.sleep(1)
                    return index
                self._fault("Unsupported simulator session method")
            edit = session_path + "edit/"
            if self.parameters["OperatingMode"] != "1":
                self._fault("Edit mode is required")
            if path == edit:
                if method == "copyApplication":
                    index = self._next_index()
                    app = copy.deepcopy(self.applications[int(args[0])])
                    app.update(Index=index, Id="sim-copy-" + str(index))
                    self.applications[index] = app
                    return index
                if method == "deleteApplication":
                    del self.applications[int(args[0])]
                    if self.active == int(args[0]):
                        self.active = 0
                    return None
                if method == "changeNameAndDescription":
                    app = self.applications[int(args[0])]
                    app["Name"], app["Description"] = args[1:3]
                    return None
                if method == "editApplication":
                    self.editing = int(args[0])
                    self.shadow = copy.deepcopy(self.applications[self.editing])
                    return None
                if method == "stopEditingApplication":
                    self.editing = self.shadow = None
                    return None
                self._fault("Unsupported simulator edit method")
            application_path = edit + "application/"
            if self.shadow is None or not path.startswith(application_path):
                self._fault("Application is not being edited")
            obj = self.shadow
            if path != application_path:
                match = __import__("re").fullmatch(r"imager_([0-9]{3})/", path[len(application_path):])
                if not match:
                    self._fault("Unknown simulator object")
                obj = self.shadow["imagers"][int(match[1])]
            if method == "getAllParameters":
                return {key: value for key, value in obj.items() if key != "imagers"}
            if method == "getAllParameterLimits":
                if obj is self.shadow:
                    return {"TriggerMode": {"min": "1", "max": "8"}}
                return {"ExposureTime": {"min": "100", "max": "100000"}}
            if method == "startCalculateAutofocus":
                json.loads(args[0])
                self.shadow["FocusDistance"] = "0.42"
                return None
            if method in {"getProgressCalculateAutofocus", "getProgressCalculateExposureTime"}:
                return 1.0
            if method == "getAutofocusDistances":
                return "0.42,0.8"
            if method == "stopCalculateAutofocus":
                return None
            if method == "startCalculateExposureTime":
                json.loads(args[0])
                obj["ExposureTime"] = "2500"
                obj["AnalogGainFactor"] = "2"
                return None
            if method == "getAutoExposureResult":
                return json.dumps({"exposureTime": 2500, "analogGainFactor": 2})
            if method == "getParameter":
                return obj[args[0]]
            if method == "setParameter":
                name, value = args
                if name not in obj:
                    self._fault("Parameter is absent")
                if name == "ExposureTime" and not 100 <= int(value) <= 100000:
                    self._fault("ExposureTime is outside limits")
                if name == "TriggerMode" and not 1 <= int(value) <= 8:
                    self._fault("TriggerMode is outside limits")
                obj[name] = value
                return None
            if method == "validate":
                return []
            if method == "save":
                self.applications[self.editing] = copy.deepcopy(self.shadow)
                if self.scenario == "uncertain-save":
                    time.sleep(1)
                return None
            if method == "getImagerConfigList":
                return [{"Id": str(index), "Name": imager["Name"]}
                        for index, imager in self.shadow["imagers"].items()]
            self._fault("Unsupported simulator application method")

    def _next_index(self):
        for index in range(1, 33):
            if index not in self.applications:
                return index
        self._fault("Application storage full")

    def pcic(self, command):
        with self.lock:
            if self.scenario == "timeout":
                time.sleep(2)
            if command == b"S?":
                return f"{self.count:010d}\t{self.ok:010d}\t{self.nok:010d}".encode()
            if command == b"T?":
                if self.scenario == "error" or not self.active or self.parameters["OperatingMode"] != "0":
                    return b"!"
                if self.applications[self.active]["TriggerMode"] != "2":
                    return b"!"
                if self.scenario == "stale":
                    return self.last or b'{"synthetic":true,"stale":true}'
                self.count += 1
                ok = bool(self.count % 3)
                self.ok += int(ok)
                self.nok += int(not ok)
                self.last = json.dumps({"synthetic": True, "frame_count": self.count,
                                        "ok": ok, "value": 100 + self.count}).encode()
                pixels = bytes((self.count + index * 3) % 256 for index in range(48))
                header = struct.pack("<12I", 251, 64 + len(pixels), 64, 3, 8, 6, 0,
                                     self.count * 1000, self.count, 0, self.count, 0) + b"\0" * 16
                chunk = header + pixels
                self.last_image = f"{len(chunk):09d}".encode() + chunk
                return self.last
            if command in {b"I01?", b"I02?"}:
                return self.last_image or b"!"
            if command == b"E?":
                return b"100001000" if self.scenario == "error" else b"000000000"
            if command == b"H?":
                return b"T? S? G? E? H? C? A? I01? I02?"
            if command == b"C?":
                return b'{"synthetic":true,"format":"json"}'
            if command == b"A?":
                return (f"{len(self.applications):03d}\t{self.active:02d}\t" +
                        "\t".join(f"{index:02d}" for index in self.applications)).encode()
            if command == b"G?":
                return b"O2D542\tSIM-O2D542-001\t127.0.0.1\t02:00:00:00:05:42\t0"
            return b"?"


class _RPCHandler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        if not 0 < length <= MAX_FRAME:
            self.send_error(413)
            return
        try:
            args, method = xmlrpc.client.loads(self.rfile.read(length))
            result = self.server.state.rpc(self.path, method, args)
            payload = xmlrpc.client.dumps((result,), methodresponse=True, allow_none=True).encode()
        except xmlrpc.client.Fault as error:
            payload = xmlrpc.client.dumps(error).encode()
        except Exception as error:
            payload = xmlrpc.client.dumps(xmlrpc.client.Fault(101000, str(error))).encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/xml")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        try:
            self.wfile.write(payload)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass


def _frame(ticket, payload):
    return f"{ticket}L{len(payload) + 6:09d}\r\n{ticket}".encode() + payload + b"\r\n"


class _PCICHandler(socketserver.BaseRequestHandler):
    def _recv(self, length):
        data = bytearray()
        while len(data) < length:
            part = self.request.recv(length - len(data))
            if not part:
                return None
            data.extend(part)
        return bytes(data)

    def handle(self):
        self.request.settimeout(5)
        try:
            while True:
                header = self._recv(16)
                if header is None:
                    return
                length = int(header[5:14])
                if not 6 <= length <= MAX_FRAME:
                    return
                body = self._recv(length)
                if body is None:
                    return
                if self.server.state.scenario == "disconnect":
                    return
                command = body[4:-2]
                result = self.server.state.pcic(command)
                ticket = header[:4].decode()
                # Combine asynchronous + synchronous frames and then fragment
                # across both header and payload boundaries on every request.
                packet = _frame("0000", b"SIMULATED_ASYNC_NOTIFICATION") + _frame(ticket, result)
                for start, end in [(0, 3), (3, 19), (19, len(packet))]:
                    self.request.sendall(packet[start:end])
        except (OSError, ValueError):
            return


class _PCICServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


class VisionSimulator:
    def __init__(self, host="127.0.0.1", rpc_port=0, pcic_port=0, scenario="normal"):
        if host not in {"127.0.0.1", "localhost"}:
            raise ValueError("The simulator binds to loopback only")
        if scenario not in {"normal", "timeout", "disconnect", "stale", "error", "uncertain-import", "uncertain-save"}:
            raise ValueError("Unknown vision simulator scenario")
        self.state = VisionState(scenario)
        self.rpc_server = ThreadingHTTPServer((host, int(rpc_port)), _RPCHandler)
        self.pcic_server = _PCICServer((host, int(pcic_port)), _PCICHandler)
        self.rpc_server.state = self.pcic_server.state = self.state
        self.threads = []

    def start(self):
        for server in (self.rpc_server, self.pcic_server):
            thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
            thread.start()
            self.threads.append(thread)
        return self

    def stop(self):
        for server in (self.rpc_server, self.pcic_server):
            if self.threads:
                server.shutdown()
            server.server_close()
        for thread in self.threads:
            thread.join(timeout=3)
        self.threads.clear()

    def config(self):
        return {"backend": "o2d", "host": "127.0.0.1",
                "rpc_port": self.rpc_server.server_address[1],
                "pcic_port": self.pcic_server.server_address[1], "timeout": 2.0,
                "source": "simulator", "permissions": {"write": True, "model": "O2D542",
                "serial": "SIM-O2D542-001", "operations": sorted(MUTATIONS)}}

    def __enter__(self):
        return self.start()

    def __exit__(self, *_):
        self.stop()
