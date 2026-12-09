"""Deterministic AL1304 service subset with an eight-byte O1D110 profile.

This simulator models the published process-data layout and selected HTTP
services. It provides synthetic measurements and no physical sensor algorithm.
"""
from __future__ import annotations

import argparse
import ipaddress
import json
import socket
import threading
import time
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

SCENARIOS = ("normal", "empty-port", "invalid", "stale", "error", "timeout", "disconnect")
ROOT = "/iolinkmaster/port[1]/iolinkdevice"


@dataclass
class SimulatorState:
    scenario: str = "normal"
    counter: int = 0
    parameters: dict[tuple[int, int], str] = field(default_factory=lambda: {(580, 0): "01", (590, 0): "02"})
    requests: list[dict[str, Any]] = field(default_factory=list)
    lock: threading.Lock = field(default_factory=threading.Lock)
    delay: float = 1.0

    def addresses(self) -> list[str]:
        paths = ["/getidentity", "/getdatamulti", "/deviceinfo/serialnumber/getdata",
                 "/deviceinfo/productcode/getdata", "/deviceinfo/swrevision/getdata", "/deviceinfo/hwrevision/getdata"]
        if self.scenario != "empty-port":
            paths.extend(ROOT + suffix for suffix in ("/vendorid/getdata", "/deviceid/getdata", "/productname/getdata",
                                                      "/pdin/getdata", "/iolreadacyclic", "/iolwriteacyclic"))
        return paths

    def value(self, address: str) -> Any:
        fields = {"/deviceinfo/serialnumber": "SIM-AL1304-001", "/deviceinfo/productcode": "AL1304",
                  "/deviceinfo/swrevision": "simulator-1", "/deviceinfo/hwrevision": "synthetic",
                  ROOT + "/vendorid": 310, ROOT + "/deviceid": 1547, ROOT + "/productname": "O1D110"}
        return fields.get(address.removesuffix("/getdata"))

    def dispatch(self, request: dict[str, Any]) -> dict[str, Any]:
        address = "/" + request.get("adr", "").strip("/")
        response = {"code": 200, "cid": request.get("cid"), "data": {}}
        data = request.get("data") or {}
        with self.lock:
            self.requests.append(request)
            if request.get("code") not in ("request", 10):
                return {**response, "code": 400}
            if address == "/gettree":
                response["data"] = {"addresses": self.addresses()}
            elif address == "/getidentity":
                response["data"] = {"product": "AL1304", "serial": "SIM-AL1304-001", "provenance": "simulator"}
            elif self.scenario == "error":
                response["code"] = 503
            elif address == "/getdatamulti":
                response["data"] = {path: {"code": 200 if self.value(path) is not None else 404,
                                           "data": {"value": self.value(path)}} for path in data.get("datatosend", [])}
            elif address not in self.addresses():
                response["code"] = 404
            elif address == ROOT + "/pdin/getdata":
                if self.scenario != "stale":
                    self.counter += 1
                distance = 500 + self.counter % 100
                # O1D110's published 64-bit PDIn. Reserved bits remain zero.
                value = (distance << 48) | (75 << 16) | 1
                response["data"] = {"value": f"{value:016X}", "valid": self.scenario not in {"invalid", "stale"},
                                    "counter": self.counter, "provenance": "simulator"}
            elif address == ROOT + "/iolreadacyclic":
                value = self.parameters.get((data.get("index"), data.get("subindex", 0)))
                response["code"] = 200 if value is not None else 404
                response["data"] = {"value": value}
            elif address == ROOT + "/iolwriteacyclic":
                key = (data.get("index"), data.get("subindex", 0))
                value = data.get("value")
                if key not in self.parameters or not isinstance(value, str) or len(value) != 2:
                    response["code"] = 400
                else:
                    try:
                        bytes.fromhex(value)
                    except ValueError:
                        response["code"] = 400
                    else:
                        self.parameters[key] = value.upper()
            else:
                response["data"] = {"value": self.value(address)}
        return response


class SimulatorHandler(BaseHTTPRequestHandler):
    server: "SimulatorServer"

    def log_message(self, *_args: Any) -> None:
        pass

    def _reply(self, payload: dict[str, Any], status: int = 200) -> None:
        raw = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        try:
            self.wfile.write(raw)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass

    def do_GET(self) -> None:
        self._reply({"code": 200, "data": {"value": self.server.state.value(self.path)}})

    def do_POST(self) -> None:
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 65536:
                raise ValueError("Invalid request length")
            request = json.loads(self.rfile.read(length))
            if not isinstance(request, dict) or not isinstance(request.get("adr"), str):
                raise ValueError("Request must be an IoT Core object")
        except (ValueError, json.JSONDecodeError):
            self._reply({"code": 400, "data": {}}, 400)
            return
        scenario = self.server.state.scenario
        if scenario == "timeout":
            time.sleep(self.server.state.delay)
        elif scenario == "disconnect":
            self.close_connection = True
            self.connection.shutdown(socket.SHUT_RDWR)
            return
        self._reply(self.server.state.dispatch(request))


class SimulatorServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address: tuple[str, int], state: SimulatorState):
        self.state = state
        super().__init__(address, SimulatorHandler)


def create_server(host: str = "127.0.0.1", port: int = 0, scenario: str = "normal") -> SimulatorServer:
    if not ipaddress.ip_address(host).is_loopback:
        raise ValueError("Simulator binds to loopback only")
    if scenario not in SCENARIOS:
        raise ValueError("Unknown simulator scenario")
    return SimulatorServer((host, port), SimulatorState(scenario=scenario))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8089)
    parser.add_argument("--scenario", choices=SCENARIOS, default="normal")
    args = parser.parse_args(argv)
    server = create_server(args.host, args.port, args.scenario)
    print(json.dumps({"backend": "iot", "base_url": f"http://{args.host}:{server.server_port}",
                      "selector": "O1D110", "provenance": "simulator", "scope": "AL1304 HTTP subset + O1D110 synthetic PDIn"}), flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
