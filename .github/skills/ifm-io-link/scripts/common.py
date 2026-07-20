"""Shared JSON envelope and error handling for IFM IO-Link tools."""

from __future__ import annotations

import json
import sys
from dataclasses import dataclass
from typing import Any

EXIT_OK = 0
EXIT_VALIDATION = 2
EXIT_TRANSPORT = 3
EXIT_DEVICE = 4
EXIT_SAFETY = 5


@dataclass
class ToolError(Exception):
    message: str
    exit_code: int = EXIT_VALIDATION
    diagnostics: dict[str, Any] | None = None

    def __str__(self) -> str:
        return self.message


def envelope(
    *,
    ok: bool,
    operation: str,
    target: Any = None,
    identity: Any = None,
    data: Any = None,
    diagnostics: Any = None,
    sources: Any = None,
) -> dict[str, Any]:
    return {
        "ok": ok,
        "operation": operation,
        "target": target,
        "identity": identity,
        "data": data,
        "diagnostics": diagnostics or [],
        "sources": sources or [],
    }


def emit(payload: dict[str, Any], *, stream: Any = None) -> None:
    print(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=False),
        file=stream or sys.stdout,
    )


def fail(operation: str, error: ToolError, *, target: Any = None) -> int:
    diagnostics: list[Any] = [{"message": error.message, "exit_code": error.exit_code}]
    if error.diagnostics:
        diagnostics.append(error.diagnostics)
    emit(
        envelope(
            ok=False,
            operation=operation,
            target=target,
            diagnostics=diagnostics,
        )
    )
    return error.exit_code
