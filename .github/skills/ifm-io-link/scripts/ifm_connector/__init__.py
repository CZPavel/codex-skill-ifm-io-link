"""Shared, standard-library IFM connector for CLI and MCP clients."""

from __future__ import annotations

import site
import sys
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

package_parent = Path(__file__).resolve().parent
checkout = next((path for path in package_parent.parents if path.name == ".github"), None)
if checkout and (checkout.parent / "VERSION").is_file():
    __version__ = (checkout.parent / "VERSION").read_text(encoding="utf-8").strip()
else:
    try:
        __version__ = version("ifm-connector")
    except PackageNotFoundError:
        __version__ = "1.3.0"


def reference_path(name: str) -> Path:
    """Find bundled reference data in a skill checkout or a Python installation."""
    if Path(name).name != name:
        raise ValueError("Reference name must be a plain filename")
    candidates = (
        package_parent.parent.parent / "references" / name,
        Path(sys.prefix) / "share" / "ifm-connector" / "references" / name,
        Path(site.getuserbase()) / "share" / "ifm-connector" / "references" / name,
    )
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    raise FileNotFoundError(f"Bundled reference is unavailable: {name}")
