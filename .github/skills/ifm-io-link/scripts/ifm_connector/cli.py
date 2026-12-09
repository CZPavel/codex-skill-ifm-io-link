"""One command-line entry point for the shared connector."""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any

from common import ToolError

from . import __version__
from .service import ConnectorService, OPERATION_ARGUMENTS, PROPERTIES, error_result, load_config


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser(description="IFM IO-Link and O2D connector",
        epilog="Node-RED: node-red-plan --run-id demo --path plan.json; node-red-deploy --plan-file plan.json --receipt-file receipt.json. Apply requires target permission, identity pins and reviewed runtime/backup coverage.")
    result.add_argument("--version", action="version", version=__version__)
    result.add_argument("--config", help="Named target JSON configuration, or IFM_CONFIG")
    result.add_argument("--target", help="Target name in configuration")
    result.add_argument("--json", action="store_true", help="Machine-readable JSON output")
    result.add_argument("operation", choices=[*OPERATION_ARGUMENTS, "mcp", "simulator"])
    result.add_argument("--args", default="{}", help="Operation arguments as one JSON object")
    result.add_argument("--arg", action="append", default=[], metavar="NAME=VALUE", help="Repeatable operation argument. JSON values are accepted")
    for name, schema in PROPERTIES.items():
        options: dict[str, Any] = {"dest": name, "default": argparse.SUPPRESS}
        if schema.get("type") == "boolean":
            options["action"] = "store_true"
        elif schema.get("type") == "integer":
            options["type"] = int
        elif schema.get("type") == "number":
            options["type"] = float
        elif schema.get("type") in {"object", "array"}:
            options["type"] = json.loads
        result.add_argument("--" + name.replace("_", "-"), **options)
    return result


def operation_arguments(args: argparse.Namespace) -> dict[str, Any]:
    try:
        arguments = json.loads(args.args)
    except ValueError as exc:
        raise ToolError(f"--args must contain valid JSON: {exc}") from exc
    if not isinstance(arguments, dict):
        raise ToolError("--args must be a JSON object")
    for entry in args.arg:
        key, separator, raw = entry.partition("=")
        if not separator or not key:
            raise ToolError("--arg must have NAME=VALUE form")
        try:
            arguments[key] = json.loads(raw)
        except ValueError:
            arguments[key] = raw
    for name in PROPERTIES:
        if hasattr(args, name):
            arguments[name] = getattr(args, name)
    return arguments


def print_result(result: dict[str, Any], json_output: bool) -> None:
    if json_output:
        print(json.dumps(result, ensure_ascii=False))
        return
    if not result["ok"]:
        print(f"FAIL {result['operation']} — {result['error']['message']}", file=sys.stderr)
        return
    target = f" [{result['target']}]" if result.get("target") else ""
    print(f"OK {result['operation']}{target}")
    print(json.dumps(result["data"], ensure_ascii=False, indent=2))


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    # Subcommands with their own lifecycle keep a dedicated parser. They accept
    # the same executable entry point and can also run as Python modules.
    raw = list(sys.argv[1:] if argv is None else argv)
    if raw and raw[0] == "simulator":
        from .simulator import main as simulator_main
        return simulator_main(raw[1:])
    args = parser().parse_args(raw)
    if args.operation == "mcp":
        from .mcp_server import serve
        return serve(config_path=args.config)
    try:
        service = ConnectorService(load_config(args.config))
        result = service.execute(args.operation, args.target, operation_arguments(args))
        print_result(result, args.json)
        return 0
    except KeyboardInterrupt:
        return 130
    except Exception as exc:
        result, code = error_result(args.operation, exc, args.target)
        print_result(result, args.json)
        return code


if __name__ == "__main__":
    sys.exit(main())
