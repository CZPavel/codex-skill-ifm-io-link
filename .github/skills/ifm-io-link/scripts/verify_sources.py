#!/usr/bin/env python3
"""Verify the local source corpus against the publishable hash registry."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

from common import ToolError, emit, envelope, fail


def hash_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser(description=__doc__)
    result.add_argument("--project-root", type=Path, required=True)
    result.add_argument(
        "--registry",
        type=Path,
        default=Path(__file__).resolve().parents[1]
        / "references"
        / "source-registry.json",
    )
    return result


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    operation = "verify_source_registry"
    try:
        registry = json.loads(args.registry.read_text(encoding="utf-8"))
        results = []
        failures = []
        for item in registry.get("local_inventory", []):
            path = args.project_root / Path(item["path"])
            if not path.is_file():
                result = {"path": item["path"], "status": "missing"}
                failures.append(result)
                results.append(result)
                continue
            actual_size = path.stat().st_size
            actual_hash = hash_file(path)
            status = (
                "ok"
                if actual_size == item["bytes"] and actual_hash == item["sha256"]
                else "mismatch"
            )
            result = {
                "path": item["path"],
                "status": status,
                "bytes": actual_size,
                "sha256": actual_hash,
            }
            results.append(result)
            if status != "ok":
                failures.append(result)
        emit(
            envelope(
                ok=not failures,
                operation=operation,
                target=str(args.project_root),
                data={"files": results, "verified": len(results) - len(failures)},
                diagnostics=failures,
                sources=[str(args.registry)],
            )
        )
        return 0 if not failures else 2
    except (OSError, json.JSONDecodeError, KeyError) as exc:
        return fail(operation, ToolError(str(exc)), target=str(args.project_root))


if __name__ == "__main__":
    sys.exit(main())
