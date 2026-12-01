"""Detect a service's stack from its own folder (code is the source of truth)."""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

FRAMEWORKS = ("fastapi", "django")


def detect_framework(service_dir: Path) -> str:
    pyproject = service_dir / "pyproject.toml"
    if not pyproject.exists():
        return "unknown"
    try:
        deps = tomllib.loads(pyproject.read_text()).get("project", {}).get("dependencies", [])
    except tomllib.TOMLDecodeError:
        return "unknown"
    names = {re.split(r"[\s\[<>=!~;]", d, maxsplit=1)[0].lower() for d in deps}
    for framework in FRAMEWORKS:
        if framework in names:
            return framework
    return "unknown"
