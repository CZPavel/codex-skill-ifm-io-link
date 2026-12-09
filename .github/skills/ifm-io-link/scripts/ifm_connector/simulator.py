"""Run the stateful HTTP and XML-RPC/PCIC simulators as one bounded service."""

from __future__ import annotations

import argparse
import json
import signal
import sys
import tempfile
import threading
from pathlib import Path

from .iot_simulator import SCENARIOS, create_server
from .vision_simulator import VisionSimulator


class Simulator:
    def __init__(self, *, host: str = "127.0.0.1", iot_port: int = 0, rpc_port: int = 0, pcic_port: int = 0, iot_scenario: str = "normal", vision_scenario: str = "normal"):
        self.iot = create_server(host, iot_port, iot_scenario)
        try:
            self.vision = VisionSimulator(host, rpc_port, pcic_port, vision_scenario)
        except Exception:
            self.iot.server_close()
            raise
        self.thread: threading.Thread | None = None

    def start(self) -> Simulator:
        self.thread = threading.Thread(target=self.iot.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        self.thread.start()
        try:
            self.vision.start()
        except Exception:
            self.stop()
            raise
        return self

    def stop(self) -> None:
        self.vision.stop()
        if self.thread is not None:
            self.iot.shutdown()
            self.thread.join(timeout=3)
            self.thread = None
        self.iot.server_close()

    def config(self) -> dict:
        host, port = self.iot.server_address[:2]
        camera = self.vision.config()
        camera["backup_dir"] = str(Path(tempfile.gettempdir()) / "ifm-simulator-backups")
        return {
            "default_target": "sim-camera",
            "targets": {
                "sim-camera": camera,
                "sim-master": {
                    "backend": "iot", "base_url": f"http://{host}:{port}",
                    "port": 1, "selector": "O1D110", "timeout": 2.0,
                    "source": "simulator", "permissions": {
                        "write": True, "model": "AL1304", "serial": "SIM-AL1304-001",
                        "operations": ["isdu-write", "pdout-write", "restore"],
                    },
                },
            },
        }

    def __enter__(self) -> Simulator:
        return self.start()

    def __exit__(self, *_):
        self.stop()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--iot-port", type=int, default=0)
    parser.add_argument("--rpc-port", type=int, default=0)
    parser.add_argument("--pcic-port", type=int, default=0)
    parser.add_argument("--iot-scenario", choices=SCENARIOS, default="normal")
    parser.add_argument(
        "--vision-scenario",
        choices=("normal", "timeout", "disconnect", "stale", "error", "uncertain-import", "uncertain-save"),
        default="normal",
    )
    parser.add_argument("--config-out", type=Path, help="Create a new target configuration for these listening ports")
    parser.add_argument("--duration", type=float, default=600, help="Maximum run time in seconds, up to 43200")
    args = parser.parse_args(argv)
    if not 0 < args.duration <= 43200:
        parser.error("--duration must be between 0 and 43200 seconds")
    stopped = threading.Event()
    previous_handlers = {}
    try:
        for event in (signal.SIGINT, signal.SIGTERM):
            previous_handlers[event] = signal.signal(event, lambda *_: stopped.set())
        with Simulator(host=args.host, iot_port=args.iot_port, rpc_port=args.rpc_port, pcic_port=args.pcic_port, iot_scenario=args.iot_scenario, vision_scenario=args.vision_scenario) as simulator:
            config = simulator.config()
            if args.config_out:
                with args.config_out.open("x", encoding="utf-8") as handle:
                    handle.write(json.dumps(config, ensure_ascii=False, indent=2) + "\n")
            print(json.dumps({"ok": True, "source": "simulator", "duration": args.duration, "config_file": str(args.config_out) if args.config_out else None, "config": config, "scope": "AL1304 HTTP subset with synthetic O1D110 PDIn and O2D542 XML-RPC/PCIC subset"}), flush=True)
            stopped.wait(args.duration)
    except Exception as exc:
        print(json.dumps({"ok": False, "error": str(exc)}), file=sys.stderr)
        return 2
    finally:
        for event, previous in previous_handlers.items():
            signal.signal(event, previous)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
