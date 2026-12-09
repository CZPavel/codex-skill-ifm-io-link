"""Standalone JSON-configured entry point for guarded O2D542 service plans."""
import argparse
import json
from pathlib import Path

from ifm_connector.o2d_service import O2DService, OPERATIONS
from ifm_connector.vision import O2DAdapter


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=sorted(OPERATIONS))
    parser.add_argument("--config", required=True, help="O2D target JSON, including explicit permissions")
    parser.add_argument("--arguments", help="Service arguments JSON file; apply defaults false")
    options = parser.parse_args(argv)
    config = json.loads(Path(options.config).read_text(encoding="utf-8"))
    args = json.loads(Path(options.arguments).read_text(encoding="utf-8")) if options.arguments else {}
    result = O2DService(O2DAdapter(config)).execute(options.operation, args)
    print(json.dumps(result, indent=2))
    return 2 if result.get("outcome") == "uncertain" else 0


if __name__ == "__main__":
    raise SystemExit(main())
