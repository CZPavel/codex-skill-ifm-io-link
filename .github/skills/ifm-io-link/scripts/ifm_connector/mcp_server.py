"""MCP JSON-RPC server over stdio with a closed set of shared operations."""

from __future__ import annotations

import argparse
import contextlib
import json
import sys
from typing import Any, TextIO

from common import ToolError

from . import __version__
from .service import ConnectorService, MUTATIONS, OFFLINE_OPERATIONS, OPERATION_ARGUMENTS, argument_schema, error_result, load_config, validate

SUPPORTED_PROTOCOLS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
MAX_MESSAGE_BYTES = 4 * 1024 * 1024
TOOLS = {"ifm_" + operation.replace("-", "_"): operation for operation in OPERATION_ARGUMENTS}


def tool_definition(name: str, operation: str) -> dict[str, Any]:
    schema = argument_schema(operation)
    schema["properties"]["target"] = {"type": "string", "minLength": 1}
    if operation not in OFFLINE_OPERATIONS:
        schema["required"].append("target")
    description = f"Execute IFM {operation} using the shared connector."
    if operation in MUTATIONS:
        description += " Defaults to a plan. apply=true requires the configured identity and operation permission plus adapter safety checks."
    if any(field in schema["properties"] for field in ("path", "profile", "backup_file", "backup_dir")):
        description += " File paths are restricted to configured mcp.read_roots/write_roots and target backup_dir."
    return {
        "name": name, "description": description, "inputSchema": schema,
        "annotations": {
            "readOnlyHint": operation not in MUTATIONS and operation != "backup",
            "destructiveHint": operation in MUTATIONS,
            "idempotentHint": operation not in MUTATIONS and operation != "backup",
            "openWorldHint": operation not in {"decode", "iodd", "targets"},
        },
    }


class MCPServer:
    def __init__(self, service: ConnectorService):
        self.service = service
        self.initialized = False

    @staticmethod
    def error(request_id: Any, code: int, message: str) -> dict[str, Any]:
        return {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}}

    def handle(self, request: Any) -> dict[str, Any] | None:
        if not isinstance(request, dict) or request.get("jsonrpc") != "2.0" or not isinstance(request.get("method"), str):
            return self.error(request.get("id") if isinstance(request, dict) else None, -32600, "Invalid JSON-RPC request")
        request_id = request.get("id")
        method = request["method"]
        if "id" not in request:
            return None
        if isinstance(request_id, (dict, list, bool)):
            return self.error(None, -32600, "Invalid JSON-RPC request id")
        params = request.get("params", {})
        if not isinstance(params, dict):
            return self.error(request_id, -32602, "params must be an object")
        if method == "initialize":
            requested = params.get("protocolVersion")
            if not isinstance(requested, str):
                return self.error(request_id, -32602, "protocolVersion is required")
            self.initialized = True
            result = {
                "protocolVersion": requested if requested in SUPPORTED_PROTOCOLS else SUPPORTED_PROTOCOLS[0],
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": "ifm-connector", "version": __version__},
                "instructions": "Use configured named targets. Mutations require apply=true and scoped permissions. Read-only master targets remain protected.",
            }
        elif method == "ping":
            result = {}
        elif not self.initialized:
            return self.error(request_id, -32002, "Initialize the MCP connection first")
        elif method == "tools/list":
            result = {"tools": [tool_definition(name, operation) for name, operation in TOOLS.items()]}
        elif method == "tools/call":
            name = params.get("name")
            if not isinstance(name, str) or name not in TOOLS:
                return self.error(request_id, -32602, "Unknown tool")
            operation = TOOLS[name]
            try:
                arguments = params.get("arguments", {})
                validate(arguments, tool_definition(name, operation)["inputSchema"])
                arguments = dict(arguments)
                target = arguments.pop("target", None)
                # Legacy tools may print diagnostics. Preserve stdout exclusively
                # for MCP messages even when a backend reports an error.
                with contextlib.redirect_stdout(sys.stderr):
                    payload = self.service.execute(operation, target, arguments, mcp=True)
            except Exception as exc:
                payload, _ = error_result(operation, exc)
            result = {"content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False)}], "structuredContent": payload, "isError": not payload["ok"]}
        else:
            return self.error(request_id, -32601, "Method not found")
        return {"jsonrpc": "2.0", "id": request_id, "result": result}


def serve(config_path: str | None = None, *, input_stream: TextIO | None = None, output_stream: TextIO | None = None) -> int:
    if input_stream is None and hasattr(sys.stdin, "reconfigure"):
        sys.stdin.reconfigure(encoding="utf-8")
    if output_stream is None and hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    incoming, outgoing = input_stream or sys.stdin, output_stream or sys.stdout
    try:
        server = MCPServer(ConnectorService(load_config(config_path)))
    except Exception as exc:
        print(f"IFM MCP configuration error: {exc}", file=sys.stderr)
        return 2
    while True:
        line = incoming.readline(MAX_MESSAGE_BYTES + 1)
        if not line:
            return 0
        if len(line.encode("utf-8")) > MAX_MESSAGE_BYTES or not line.endswith("\n"):
            print("IFM MCP message exceeded its size limit or was incomplete", file=sys.stderr)
            return 2
        try:
            request = json.loads(line, parse_constant=reject_constant)
            response = server.handle(request)
        except ValueError:
            response = server.error(None, -32700, "Parse error")
        except Exception as exc:
            print(f"IFM MCP request failed: {exc}", file=sys.stderr)
            response = server.error(None, -32603, "Internal server error")
        if response is not None:
            outgoing.write(json.dumps(response, ensure_ascii=False, allow_nan=False) + "\n")
            outgoing.flush()


def reject_constant(value: str) -> None:
    raise ValueError(f"Invalid JSON numeric constant: {value}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config")
    return serve(parser.parse_args(argv).config)


if __name__ == "__main__":
    sys.exit(main())
